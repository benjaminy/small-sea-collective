"""Micro tests for one direct connection. Everything stays on loopback."""

import asyncio
import os

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import pytest
from iroh import iroh_ffi
from small_sea_live import link

LOOPBACK = ["127.0.0.1:0", "[::1]:0"]
SESSION = b"s" * link.SESSION_ID_BYTES


def _key():
    secret = os.urandom(32)
    return secret, Ed25519PrivateKey.from_private_bytes(secret).public_key().public_bytes_raw()


def _run(story):
    async def main():
        (alice_secret, alice), (bob_secret, bob) = _key(), _key()
        listener = await link.open_endpoint(alice_secret, LOOPBACK)
        dialer = await link.open_endpoint(bob_secret, LOOPBACK)
        try:
            async with asyncio.timeout(20):
                await story(listener, alice, dialer, bob)
        finally:
            await listener.close()
            await dialer.close()

    asyncio.run(main())


async def _let_in_next(listener, admit):
    return await link.let_in(await listener.accept_next(), admit, lambda: 12.5)


def test_messages_pass_and_each_side_knows_the_other():
    async def story(listener, alice, dialer, bob):
        seen = []
        answering = asyncio.create_task(_let_in_next(listener, lambda *caller: seen.append(caller)))
        at_bob, seconds_left = await link.dial(dialer, alice, link.addresses_of(listener), SESSION)
        at_alice = await answering
        assert seen == [(bob, SESSION)]
        assert seconds_left == 12.5
        assert link.send(at_alice, b"by the main gate")
        assert await link.receive(at_bob) == b"by the main gate"
        link.close(at_alice, link.TIME_RAN_OUT)
        with pytest.raises(link.Closed) as closed:
            await link.receive(at_bob)
        assert closed.value.code == link.TIME_RAN_OUT
        assert not link.send(at_alice, b"too late")

    _run(story)


def test_a_caller_who_is_not_admitted_learns_only_the_code():
    async def story(listener, alice, dialer, _bob):
        answering = asyncio.create_task(_let_in_next(listener, lambda *caller: link.REFUSED))
        with pytest.raises(link.Closed) as closed:
            await link.dial(dialer, alice, link.addresses_of(listener), SESSION)
        assert closed.value.code == link.REFUSED
        assert await answering is None

    _run(story)


def test_a_computer_without_the_expected_key_cannot_answer():
    async def story(listener, _alice, dialer, _bob):
        answering = asyncio.create_task(_let_in_next(listener, lambda *caller: None))
        _secret, somebody_else = _key()
        with pytest.raises(link.Closed) as closed:
            await link.dial(dialer, somebody_else, link.addresses_of(listener), SESSION)
        assert closed.value.code is None
        assert await answering is None

    _run(story)


def test_the_host_can_call_a_guest_that_could_not_reach_it():
    async def story(host, alice, guest, bob):
        async def call(admit):
            async def take():
                return await link.take_call(await guest.accept_next(), alice, SESSION)

            return await asyncio.gather(
                link.call_back(host, bob, link.addresses_of(guest), admit, lambda: 12.5), take(),
                return_exceptions=True)

        seen = []
        at_alice, (at_bob, seconds_left) = await call(lambda *caller: seen.append(caller))
        assert seen == [(bob, SESSION)] and seconds_left == 12.5
        assert link.send(at_alice, b"by the main gate")
        assert await link.receive(at_bob) == b"by the main gate"

        nothing, refused = await call(lambda *caller: link.ANSWERED_ELSEWHERE)
        assert nothing is None and refused.code == link.ANSWERED_ELSEWHERE

    _run(story)


def test_a_guest_takes_calls_only_from_its_host():
    async def story(stranger, _stranger, guest, bob):
        calling = asyncio.create_task(link.call_back(
            stranger, bob, link.addresses_of(guest), lambda *caller: None, lambda: 12.5))
        _secret, alice = _key()
        assert await link.take_call(await guest.accept_next(), alice, SESSION) is None
        with pytest.raises(link.Closed) as closed:
            await calling
        assert closed.value.code == link.REFUSED

    _run(story)


def test_giving_up_on_a_slow_handshake_does_not_look_like_stopping(monkeypatch):
    monkeypatch.setattr(link, "HANDSHAKE_SECONDS", 0.5)

    async def story(host, alice, guest, bob):
        async def silent(endpoint):
            connection = await (await (await endpoint.accept_next()).accept()).connect()
            return await link.wait_closed(connection)

        def admit(*_caller):
            return None

        with pytest.raises(link.Closed):
            waiting = asyncio.create_task(silent(guest))
            await link.call_back(host, bob, link.addresses_of(guest), admit, lambda: 12.5)
        assert await waiting is None

        with pytest.raises(link.Closed):
            waiting = asyncio.create_task(silent(host))
            await link.dial(guest, alice, link.addresses_of(host), SESSION)
        assert await waiting is None

        letting_in = asyncio.create_task(_let_in_next(host, admit))
        asks_nothing = await link._dial(guest, alice, link.addresses_of(host))
        assert await link.wait_closed(asks_nothing) is None
        assert await letting_in is None

    _run(story)


def test_the_endpoint_listens_only_where_we_asked():
    async def story(listener, _alice, _dialer, _bob):
        assert {a.rsplit(":", 1)[0] for a in listener.bound_sockets()} == {"127.0.0.1", "[::1]"}
        assert sorted(link.addresses_of(listener)) == sorted(listener.bound_sockets())

    _run(story)


def test_a_route_is_named_without_its_address():
    assert {address: link.kind_of(address) for address in (
        "127.0.0.1:1", "[::1]:1", "192.168.1.5:1", "[fe80::1%en0]:1", "100.101.102.103:1", "8.8.8.8:1",
        "[fd7a:115c:a1e0::1]:1", "[fd00::1]:1", "https://relay.example./",
        "[::ffff:192.168.1.5]:1")} == {
        "127.0.0.1:1": "this computer", "[::1]:1": "this computer",
        "192.168.1.5:1": "the local network", "[fe80::1%en0]:1": "the local network",
        "[::ffff:192.168.1.5]:1": "the local network",
        "[fd00::1]:1": "the local network", "https://relay.example./": "a relay",
        "100.101.102.103:1": link.TAILSCALE, "[fd7a:115c:a1e0::1]:1": link.TAILSCALE, "8.8.8.8:1": "the internet"}


def test_we_hear_when_our_address_changes():
    """Iroh calls back on a thread of its own, which a pretend link wouldn't show."""
    async def story(listener, _alice, _dialer, _bob):
        added = "192.0.2.7:1234"

        async def hear_it():
            known = link.addresses_of(listener)
            while added not in known:  # Iroh may find others by itself
                known = await link.new_addresses(listener, known)

        waiting = asyncio.create_task(hear_it())
        await asyncio.sleep(0.2)
        assert not waiting.done()
        await listener.add_external_addr(added)
        await asyncio.wait_for(waiting, 5)

    _run(story)


def test_we_hear_which_path_is_used():
    async def story(listener, alice, dialer, _bob):
        letting_in = asyncio.create_task(_let_in_next(listener, lambda caller, session: None))
        connection, _left = await link.dial(dialer, alice, link.addresses_of(listener), SESSION)
        heard = []
        watching = asyncio.create_task(link.watch_routes(connection, lambda *path: heard.append(path), None))
        async with asyncio.timeout(5):
            while ("this computer", True) not in heard:
                await asyncio.sleep(0.01)
        watching.cancel()
        await letting_in

    _run(story)


def test_we_hear_that_reports_about_paths_were_lost():
    async def main():
        lost = asyncio.get_running_loop().create_future()
        on_path = link._OnPath(asyncio.get_running_loop(), None, lost.set_result)
        await on_path.on_event(iroh_ffi.PathEvent.LAGGED(3))
        assert await asyncio.wait_for(lost, 5) == 3

    asyncio.run(main())
