"""Ways for a newcomer to use what several people say is newest in a folder.

All of them are design B with a list of old keys. They differ only in what Bob's
computer does with a report such as "Carol says that commit X is the newest in
Alice's folder". `OneKeyEachListedWithHeads` in model.py keeps the first report.
"""

from Experiments.keys_for_kept_work.model import (
    CannotOpen, OldCopy, OneKeyEachListedWithHeads, Rejected,
)


class AskFirst(Exception):
    """A person has to decide before this computer publishes."""


class Look(OneKeyEachListedWithHeads):
    """Keep every report. Each is a reason to look, never a fact.

    A report is answered once the folder itself holds the reported commit.
    Until then, reading works and this computer has a question for its person.
    """

    def setup(self):
        self.reports = {}  # head path -> {(who said it, what they said)}
        self.settled = set()  # reports that a person has dealt with
        super().setup()

    def receive(self, path):
        sender, value = self.unseal(path)
        ours = dict(self.newest)
        super().receive(path)
        self.newest = ours  # only what this computer saw for itself
        for head_path, said in value.get("newest", {}).items():
            self.reports.setdefault(head_path, set()).add((sender, said))

    def reported_commit(self, head_path, said):
        return said

    def questions(self, head_path):
        """The reports that the folder, as this computer last saw it, doesn't bear out."""
        if head_path not in self.newest:
            return set()  # not looked at yet, so there is nothing to ask a person
        found, asked = self.ancestry(self.newest[head_path]), set()
        for who, said in self.reports.get(head_path, ()):
            if (head_path, who, said) in self.settled:
                continue
            try:
                commit = self.reported_commit(head_path, said)
            except Rejected:
                continue  # forged, so it says nothing
            if commit not in found:
                asked.add((who, said))
        return asked

    def settle(self, head_path):
        """The person has looked into the open questions about this folder."""
        self.settled |= {(head_path, *question) for question in self.questions(head_path)}

    def publish(self, folder, onto="now"):
        open_questions = {
            path: asked for path in self.reports
            if path.split("/")[1] == folder and (asked := self.questions(path))
        }
        if open_questions:
            raise AskFirst(open_questions)
        return super().publish(folder, onto)


class NewerWins(Look):
    """The rule we first suggested: if one commit builds on another, the newer one stands."""

    def fetch(self, person, folder):
        head = super().fetch(person, folder)
        for _, said in self.reports.get(f"{person}/{folder}/head", ()):
            if said in self.commits and said != head and head in self.ancestry(said):
                raise OldCopy(f"{said} is newer")
        return head


class LookWithProof(Look):
    """A report carries the signed upload that it is about, not just a commit's name."""

    def setup(self):
        self.proofs = {}  # head path -> the newest signed head this computer saw
        super().setup()

    def head_value(self, path, commit):
        return {"upload": path, "commit": commit}

    def fetch(self, person, folder):
        head = super().fetch(person, folder)
        path = f"{person}/{folder}/head"
        self.proofs[path] = self.store.now[path]
        return head

    def publish(self, folder, onto="now"):
        won, path = super().publish(folder, onto)
        if won:
            head_path = f"{self.person}/{folder}/head"
            self.proofs[head_path] = self.store.now[head_path]
        return won, path

    def welcome(self, newcomer):
        proofs = {path: data.decode() for path, data in self.proofs.items()}
        return {**super().welcome(newcomer), "newest": proofs}

    def reported_commit(self, head_path, said):
        try:
            return self.open_stored(head_path, said.encode())["commit"]
        except CannotOpen:
            return None  # it may be true, so it stays a question
        except (ValueError, KeyError, TypeError):
            raise Rejected("not a signed upload") from None
