"""Micro tests for one WebRTC connection. Everything stays on loopback, without a relay."""

import asyncio
import re

import pytest
from aioice import ice, stun
from small_sea_live import link, webrtc


@pytest.fixture(autouse=True)
def _loopback(monkeypatch):
    # aioice listens on every address except this one.
    monkeypatch.setattr(ice, "get_host_addresses", lambda use_ipv4, use_ipv6: ["127.0.0.1"])


def _run(story):
    async def main():
        async with asyncio.timeout(20):
            host = await webrtc.invite([])
            guest = await webrtc.answer(host.description, [])
            try:
                await story(host, guest)
            finally:
                for connection in (host, guest):
                    webrtc.close(connection, link.STOPPED)
                    await webrtc.finished(connection)

    asyncio.run(main())


async def _meet(host, guest, code=None):
    return await asyncio.gather(
        webrtc.let_in(host, guest.description, lambda: code, lambda: 12.5),
        webrtc.wait_to_be_let_in(guest), return_exceptions=True)


def _with_another_fingerprint(description):
    return re.sub(r"(a=fingerprint:\S+ )(\S\S)",
                  lambda m: m[1] + ("00" if m[2] != "00" else "11"), description)


def test_messages_pass_and_the_guest_hears_why_it_ended():
    async def story(host, guest):
        assert await _meet(host, guest) == [True, 12.5]
        biggest = b"x" * link.MAX_MESSAGE_BYTES
        assert webrtc.send(host, biggest)
        assert await webrtc.receive(guest) == biggest
        with pytest.raises(ValueError):
            webrtc.send(host, biggest + b"x")
        webrtc.close(host, link.TIME_RAN_OUT)
        with pytest.raises(link.Closed) as closed:
            await webrtc.receive(guest)
        assert closed.value.code == link.TIME_RAN_OUT
        assert not webrtc.send(host, b"too late")

    _run(story)


def test_a_guest_who_is_not_admitted_learns_only_the_code():
    async def story(host, guest):
        let_in, refused = await _meet(host, guest, link.REFUSED)
        assert not let_in and refused.code == link.REFUSED

    _run(story)


def test_a_guest_must_hold_the_certificate_that_its_answer_names():
    """Such as a stranger who somehow learned the rest of the answer."""
    async def story(host, guest):
        swapped = _with_another_fingerprint(guest.description)
        assert swapped != guest.description
        asked = []
        with pytest.raises(link.Closed):
            await webrtc.let_in(host, swapped, lambda: asked.append("admit"), lambda: 12.5)
        assert not asked and not webrtc.send(host, b"by the main gate") and not guest._let_in.is_set()

    _run(story)


def test_a_host_must_hold_the_certificate_that_its_invitation_names():
    async def story(host, _guest):
        swapped = _with_another_fingerprint(host.description)
        guest = await webrtc.answer(swapped, [])
        letting_in = asyncio.create_task(webrtc.let_in(host, guest.description, lambda: None, lambda: 12.5))
        with pytest.raises(link.Closed):
            await webrtc.wait_to_be_let_in(guest)
        letting_in.cancel()  # this host hears nothing, and would try for longer

    _run(story)


def test_a_quiet_app_stays_connected_but_a_vanished_computer_is_noticed(monkeypatch):
    monkeypatch.setattr(webrtc, "CHECK_SECONDS", 0.1)
    monkeypatch.setattr(webrtc, "LOST_SECONDS", 0.5)

    async def story(host, guest):
        await _meet(host, guest)
        await asyncio.sleep(1.5)
        assert webrtc.send(host, b"after a long silence")
        assert await webrtc.receive(guest) == b"after a long silence"

        guest._say = lambda **what: True  # as if none of its checks arrived
        assert await webrtc.wait_closed(host) is None
        guest._closed.set()

    _run(story)


def test_an_answer_that_makes_no_sense_is_only_a_failed_attempt():
    async def story(host, _guest):
        with pytest.raises(link.Closed) as closed:
            await webrtc.let_in(host, "nonsense", lambda: None, lambda: 12.5)
        assert closed.value.code is None

    _run(story)


def test_the_guest_keeps_waiting_for_a_host_that_has_not_seen_its_answer():
    async def story(_host, guest):
        ice_connection = guest._peer.sctp.transport.transport._connection
        assert ice_connection._remote_candidates_expected()  # aioice gives up only without this

    _run(story)


def test_nobody_but_the_relays_we_name_is_asked_for_help():
    """aiortc would otherwise ask Google for our public address."""
    async def story(host, _guest):
        assert host._peer.sctp.transport.transport._connection.stun_server is None

    _run(story)


def test_tailscale_addresses_can_be_left_out():
    description = "v=0\r\n" + "".join(
        f"a=candidate:1 1 udp 1 {ip} 50000 typ host\r\n" for ip in ("192.0.2.1", "100.64.1.2", "fd7a:115c:a1e0::1", "x.local"))
    left = webrtc.without_tailscale(description)
    assert [line.split()[4] for line in left.splitlines()[1:]] == ["192.0.2.1", "x.local"]


def test_a_relay_address_that_makes_no_sense_is_skipped():
    async def story(host, _guest):
        relays = [{"urls": ["stun:"]}, {"urls": ["http://r", "turn:127.0.0.1:99999"], "username": "u", "credential": "p"}]
        guest = await webrtc.answer(host.description, relays)
        assert not guest.has_relay
        assert await _meet(host, guest) == [True, 12.5]
        webrtc.close(guest, link.STOPPED)

    _run(story)


def test_an_unanswered_invitation_keeps_its_public_address(monkeypatch):
    """A router forgets an address that nobody uses."""
    monkeypatch.setattr(webrtc, "KEEP_SECONDS", 0.05)

    class Helper(asyncio.DatagramProtocol):
        """It tells whoever asks what their address is, and counts what else arrives."""
        kept = 0

        def connection_made(self, transport):
            self.transport = transport

        def datagram_received(self, data, sender):
            message = stun.parse_message(data)
            if message.message_class == stun.Class.INDICATION:
                self.kept += 1
                return
            answer = stun.Message(message_method=stun.Method.BINDING, message_class=stun.Class.RESPONSE,
                                  transaction_id=message.transaction_id)
            answer.attributes["XOR-MAPPED-ADDRESS"] = sender
            self.transport.sendto(bytes(answer), sender)

    async def main():
        transport, helper = await asyncio.get_running_loop().create_datagram_endpoint(
            Helper, local_addr=("127.0.0.1", 0))
        host = await webrtc.invite([{"urls": ["stun:127.0.0.1:%d" % transport.get_extra_info("sockname")[1]]}])
        async with asyncio.timeout(5):
            while helper.kept < 3:
                await asyncio.sleep(0.02)
        webrtc.close(host, link.STOPPED)
        await webrtc.finished(host)
        await asyncio.sleep(0.1)
        after = helper.kept
        await asyncio.sleep(0.2)
        assert helper.kept == after
        transport.close()

    asyncio.run(main())
