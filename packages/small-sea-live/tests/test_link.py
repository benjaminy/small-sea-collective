"""Micro tests for one direct connection. Everything stays on loopback."""

import asyncio
import os

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import pytest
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


def test_the_endpoint_listens_only_where_we_asked():
    async def story(listener, _alice, _dialer, _bob):
        assert {a.rsplit(":", 1)[0] for a in listener.bound_sockets()} == {"127.0.0.1", "[::1]"}
        assert sorted(link.addresses_of(listener)) == sorted(listener.bound_sockets())

    _run(story)
