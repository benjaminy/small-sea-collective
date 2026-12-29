"""Sign an app's commits and judge fetched history through the person's own Hub.

Git signs each commit by running `small-sea-git-sign`, which asks the Hub to
sign with this berth's key. The commit message carries a work context naming
the team, berth, purpose, and the authority view this device holds when the
commit is made. A fetched history is accepted only if the Hub judges every
commit in it authorized.

That means every commit was signed by some teammate, not necessarily by the one
whose storage it came from. An app that says "Bob brought this" must also compare
the `teammate_id` that SmallSeaSession.verify_history gives for each commit.

The signer talks to the Hub through an async session over an
httpx.AsyncClient the caller owns.
"""

import os
import shutil

from cod_sync.git import signing_git_env
from cod_sync.work_context import WorkContext, commit_message_with_context


class UnauthorizedHistory(Exception):
    def __init__(self, head, refusals):
        super().__init__(f"history at {head} has {len(refusals)} commit(s) the Hub did not authorize: "
                         f"{refusals[0]['result']} ({refusals[0]['reason']})")
        self.head = head
        self.refusals = refusals


class HubSigner:
    def __init__(self, session, team_id, berth_id, env, purpose):
        """Use HubSigner.open."""
        self.session = session
        self.team_id, self.berth_id = team_id, berth_id
        self.env = env
        self.purpose = purpose

    @classmethod
    async def open(cls, session, hub_url, purpose):
        """session: a SmallSeaSession with the Hub at hub_url. purpose: such as "TideTable/calendar"."""
        program = shutil.which("small-sea-git-sign")
        if program is None:
            raise FileNotFoundError("small-sea-git-sign is not on PATH")
        info = await session.session_info()
        env = signing_git_env(
            os.environ, program=program, public_key=await session.signing_public_key(),
            extra_env={"SMALL_SEA_HUB_URL": hub_url, "SMALL_SEA_SESSION_TOKEN": session.token})
        return cls(session, info["team_id"], info["berth_id"], env, purpose)

    async def message(self, message):
        authority_view = await self.session.authority_view()
        context = WorkContext("commit", self.team_id, self.berth_id, self.purpose, authority_view)
        return commit_message_with_context(message, context)

    async def verify_history(self, repo, head):
        result = await self.session.verify_history(repo.git_dir, head)
        refusals = [c for c in result["commits"] if c["result"] != "authorized"]
        if refusals:
            raise UnauthorizedHistory(head, refusals)
