"""Rendezvous without a map: a list of who can see me, and where the others are.

This app talks only to its own Hub, and never sees a key, a computer or an
address. The Hub decides whose computer it is talking to and when time is up.
This file decides what a position is, which of two is newer, and what to show.

Each reading says how many seconds were left when it was taken. Both computers
count down to the same moment, so the difference is the reading's age, even if
their clocks disagree or the message spent an hour in a sleeping computer.
"""

import json
import math
import time
from contextlib import suppress

import anyio
import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

REPEAT_SECONDS = 2  # a message may be lost, so send the latest reading again this often

WHY_ENDED = {
    "stopped_here": "you stopped",
    "stopped_there": "{name} stopped",
    "time_ran_out": "time ran out",
    "removed": "{name} is no longer in this team",
    "answered_elsewhere": "you're seeing this on another of your computers",
    "unreachable": "{name} couldn't be reached",
    "offer_gone": "{name}'s invitation is no longer available",
    "no_such_offer": "the invitation is no longer open",
    "no_computer_to_offer_to": "{name} has no computer that can receive it yet",
}


class AlreadyOpen(Exception):
    """There is already a session with this person in this direction. Stop it first."""


class _Session:
    """What the Hub says about one live session."""

    def __init__(self, name):
        self.name = name
        self.id = None
        self.state = "starting"
        self.ended_because = None
        self.ends_at = None  # by this computer's clock

    def left(self) -> float:
        return self.ends_at - time.time()

    def report(self, report: dict):
        self.id = report.get("id", self.id)
        self.state = report.get("state", self.state)
        self.ended_because = report.get("ended_because")
        if "seconds_left" in report:
            self.ends_at = time.time() + report["seconds_left"]

    def over(self) -> bool:
        return self.state == "ended" or (self.ends_at is not None and self.left() <= 0)

    def why_over(self) -> str:
        because = self.ended_because or "time_ran_out"
        return WHY_ENDED.get(because, because).format(name=self.name)

    def until(self) -> str:
        return time.strftime("%H:%M", time.localtime(self.ends_at))


class Sharing(_Session):
    """Someone who can see where I am."""

    def line(self) -> str:
        if self.over():
            return f"{self.name} can't see where you are: {self.why_over()}."
        return {
            "starting": f"Inviting {self.name}. They can't see the invitation yet.",
            "connected": f"{self.name} can see where you are, on one of their computers, until {self.until()}.",
            "interrupted": f"{self.name} isn't receiving right now. Sharing resumes by itself until {self.until()}.",
        }.get(self.state, f"Waiting for {self.name} to answer. The invitation can take a minute to reach them.")


class Following(_Session):
    """Someone whose position I receive. Only the latest is kept, in memory."""

    def __init__(self, name):
        super().__init__(name)
        self.place = None
        self.left_when_taken = None

    def report(self, report):
        super().report(report)
        if self.over():
            self.place = self.left_when_taken = None

    def received(self, message: bytes):
        try:
            reading = json.loads(message)
            left, (latitude, longitude) = float(reading["left"]), map(float, reading["at"])
        except (KeyError, TypeError, ValueError):
            return
        if not all(map(math.isfinite, (left, latitude, longitude))):
            return
        if self.left_when_taken is None or left < self.left_when_taken:
            self.left_when_taken, self.place = left, (latitude, longitude)

    def age(self) -> float:
        return max(0, self.left_when_taken - self.left())

    def line(self) -> str:
        if self.over():
            return f"You can't see where {self.name} is: {self.why_over()}."
        if self.place is None:
            where = "no position yet"
        else:
            where = f"{self.place[0]:.5f}, {self.place[1]:.5f}, {self.age():.0f} seconds ago"
        trying = ", trying to reconnect" if self.state == "interrupted" else ""
        return f"{self.name}: {where}{trying}."


class Rendezvous:
    """One person's app. Use it as `async with Rendezvous(...) as app`."""

    def __init__(self, hub_url: str, token: str):
        self.live_url = hub_url.replace("http", "ws", 1) + "/live"
        self.headers = {"Authorization": f"Bearer {token}"}
        self.http = httpx.AsyncClient(base_url=hub_url, headers=self.headers, timeout=30)
        self.sharing: dict[str, Sharing] = {}  # by teammate ID
        self.following: dict[str, Following] = {}
        self._stop: dict[_Session, anyio.CancelScope] = {}
        self._here = None  # my latest reading, and when I took it

    async def __aenter__(self):
        self._tasks = anyio.create_task_group()
        await self._tasks.__aenter__()
        return self

    async def __aexit__(self, *exn):
        self._tasks.cancel_scope.cancel()
        await self._tasks.__aexit__(*exn)
        await self.http.aclose()

    async def _get(self, path):
        return (await self.http.get(path)).raise_for_status().json()

    async def teammates(self) -> dict[str, str]:
        """Names, by teammate ID."""
        return {peer["teammate_id"]: peer["label"] for peer in (await self._get("/session/peers"))["peers"]}

    async def invitations(self) -> list[dict]:
        """Who is waiting for me to answer. Each says who, by teammate ID, and which invitation."""
        return [entry for entry in (await self._get("/live"))["live"]
                if (entry["direction"], entry["state"]) == ("incoming", "offered")]

    async def share_with(self, teammate_id: str, seconds: float):
        """Invite one teammate to see where I am. They can't invite anyone else."""
        sharing = self._claim(self.sharing, teammate_id, Sharing((await self.teammates())[teammate_id]))
        request = {"to": teammate_id, "until": time.time() + seconds}
        self._tasks.start_soon(self._hold, sharing, request, self._send_readings)

    async def follow(self, invitation: dict):
        """See where they are. This doesn't show them where I am."""
        teammate_id = invitation["with"]
        following = self._claim(self.following, teammate_id, Following((await self.teammates())[teammate_id]))
        self._tasks.start_soon(self._hold, following, {"accept": invitation["id"]}, None)

    def _claim(self, sessions, teammate_id, session):
        # Replacing an open session would leave it running with nothing here to stop it.
        if teammate_id in sessions and not sessions[teammate_id].over():
            raise AlreadyOpen(sessions[teammate_id].line())
        sessions[teammate_id] = session
        return session

    def stop(self, session: _Session):
        self._stop[session].cancel()

    def moved(self, latitude: float, longitude: float):
        """Take a new reading of where I am. Everyone I share with gets it."""
        self._here = ((latitude, longitude), time.time())

    async def _hold(self, session, request, send):
        """Keep the Hub's WebSocket open, because closing it is what stops the session."""
        with anyio.CancelScope() as self._stop[session]:
            async with connect(self.live_url, additional_headers=self.headers) as socket:
                await socket.send(json.dumps(request))
                async with anyio.create_task_group() as tasks:
                    if send is not None:
                        tasks.start_soon(send, session, socket)
                    with suppress(ConnectionClosed):
                        async for message in socket:
                            if isinstance(message, bytes):
                                session.received(message)
                            else:
                                session.report(json.loads(message))
                    tasks.cancel_scope.cancel()
        if session.state != "ended":
            stopped = self._stop[session].cancelled_caught
            session.report({"state": "ended", "ended_because": "stopped_here" if stopped else "the Hub stopped"})

    async def _send_readings(self, sharing, socket):
        sent, sent_at = None, 0.0
        while True:
            due = self._here is not sent or time.time() - sent_at >= REPEAT_SECONDS
            if sharing.state != "connected":
                sent = None  # so that they get one as soon as they're back
            elif self._here is not None and due:
                place, taken_at = self._here
                with suppress(ConnectionClosed):
                    await socket.send(json.dumps({"left": sharing.ends_at - taken_at, "at": place}).encode())
                sent, sent_at = self._here, time.time()
            await anyio.sleep(0.1)

    async def who_can_see_me(self) -> list[str]:
        """Ask the Hub, which also knows of sessions that another window opened. Then add those that ended here."""
        names, lines, open_to = await self.teammates(), [], set()
        for entry in (await self._get("/live"))["live"]:
            if entry["direction"] == "outgoing":
                sharing = Sharing(names.get(entry["with"], "Someone who has left the team"))
                sharing.report(entry)
                mine = self.sharing.get(entry["with"])
                # The Hub can list a new session just before it tells us the session's ID.
                ours = mine is not None and mine.id in (None, entry["id"])
                lines.append(sharing.line() + ("" if ours else " You started this in another window."))
                open_to.add(entry["with"])
        return lines + [s.line() for i, s in self.sharing.items() if i not in open_to]

    async def screen(self) -> str:
        names = await self.teammates()
        lines = [f"{names[i['with']]} wants to share their location with you. They won't see where you are."
                 for i in await self.invitations()]
        lines += await self.who_can_see_me()
        lines += [s.line() for s in self.following.values()]
        return "\n".join(lines) or "Nobody is sharing."
