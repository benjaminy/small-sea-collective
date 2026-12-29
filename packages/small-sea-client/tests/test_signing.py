"""Micro tests for the signer that apps share, against a pretend Hub.

test_git_signing.py covers the program that Git runs, and the apps' own tests
sign and verify through a real Hub.
"""

import httpx
import pytest

from cod_sync.async_repo import Repo
from cod_sync.work_context import WorkContext, context_from_commit_bytes
from small_sea_client.client import SmallSeaSession
from small_sea_client.signing import HubSigner, UnauthorizedHistory

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _hub(commits=()):
    answers = {
        "/session/info": {"team_id": "team", "berth_id": "berth"},
        "/session/signing_key": {"public_key": "ssh-ed25519 AAAA"},
        "/session/authority_view": {"authority_view": "dmlldw"},
        "/session/verify": {"view_identifier": "dmlldw", "commits": list(commits)},
    }
    http = httpx.AsyncClient(base_url="http://hub", transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json=answers[request.url.path])))
    return HubSigner.open(SmallSeaSession(http, "token"), "http://hub", "MyApp/card")


async def test_a_message_names_the_team_berth_and_purpose():
    signer = await _hub()
    message = await signer.message("Hello")
    commit = (f"tree {'0' * 40}\nauthor A <> 0 +0000\ncommitter A <> 0 +0000\n\n{message}").encode()
    assert context_from_commit_bytes(commit, unsigned=True) == WorkContext("commit", "team", "berth", "MyApp/card", b"view")
    assert signer.env["SMALL_SEA_SESSION_TOKEN"] == "token"


async def test_one_refused_commit_refuses_the_history(tmp_path):
    good = {"commit": "a" * 40, "result": "authorized", "reason": "", "teammate_id": "t1"}
    bad = {"commit": "b" * 40, "result": "unsigned", "reason": "no signature", "teammate_id": None}
    repo = Repo(tmp_path)
    await (await _hub([good])).verify_history(repo, "a" * 40)
    with pytest.raises(UnauthorizedHistory, match="no signature") as refused:
        await (await _hub([good, bad])).verify_history(repo, "b" * 40)
    assert refused.value.refusals == [bad]
