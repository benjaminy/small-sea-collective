"""When should a computer make a new key, and whose keys may it pass on?

Builds on "B without locks" from model.py. Here computers learn who has been
added and removed from signed records, which arrive separately from keys, and
a computer that is switched off learns several things at once.
"""

import json

from Experiments.keys_for_kept_work.model import OneKeyEachListed, Rejected, digest, pack


class Listening(OneKeyEachListed):
    # When to make a new key:
    #   "compare members"    someone who was accepted at the last look isn't now (today's rule)
    #   "remember people"    someone was removed who isn't in the key's list of removed people
    #   "remember removals"  the same, but the list holds each removal and not each person
    rule = "remember removals"
    # Keep back another computer's key if it was made after a removal we haven't heard of.
    holds_back = True

    def setup(self):
        self.removals = {}  # id -> signed statement that some computers are out
        self.made_under = {}  # key id -> what its maker knew to be removed
        self.last_look = set()
        self.sent = {}  # computer -> the key ids we last sent it
        self.keys_made = 0
        super().setup()

    # --- records ---

    def remove(self, person, names):
        """A person decides this at one computer. It tells nobody else by itself."""
        body = {"person": person, "names": sorted(names), "by": self.name}
        made = {"body": body, "signature": self.sign("removal", body)}
        self.removals[digest(pack(made))] = made

    def hear(self, other):
        """Fetch another computer's records, as reading its Core would."""
        self.learn_records(other.records)
        for removal_id, made in other.removals.items():
            if digest(pack(made)) != removal_id:
                raise Rejected("a removal that doesn't match its id")
            self.check(self.cards()[made["body"]["by"]], "removal", made["body"], made["signature"])
            self.removals[removal_id] = made

    @property
    def dropped(self):
        return {name for made in self.removals.values() for name in made["body"]["names"]}

    @dropped.setter
    def dropped(self, value):
        pass  # the model's own list; here it follows from the records

    def accepted(self):
        return set(self.cards()) - self.dropped - {self.name}

    # --- keys ---

    def known_removed(self):
        if self.rule == "remember people":
            return {made["body"]["person"] for made in self.removals.values()}
        return set(self.removals)

    def fresh_key(self):
        super().fresh_key()
        self.keys_made += 1
        self.made_under[self.mine] = self.known_removed()

    def check_for_removals(self):
        if self.rule == "compare members":
            now = self.accepted()
            stale = bool(self.last_look - now)
            self.last_look = now
        else:
            stale = not self.known_removed() <= self.made_under[self.mine]
        if stale:
            self.fresh_key()

    def list_to_send(self):
        """My keys and those of my person's other computers, by writer."""
        cards, chosen = self.cards(), {}
        for writer, held in self.seeds.items():
            if cards[writer]["person"] != self.person:
                continue
            chosen[writer] = [
                key for key in held
                if writer == self.name or not self.holds_back
                or self.made_under.get(key, set()) <= self.known_removed()
            ]
        return chosen

    def deliver(self, everyone):
        """Send the list to each accepted computer whose last one was different."""
        self.check_for_removals()
        chosen = self.list_to_send()
        for name in sorted(self.accepted()):
            if self.sent.get(name) != chosen:
                everyone[name].inbox.append(self.seal(self.cards()[name], {
                    "seeds": {w: [self.seeds[w][k].hex() for k in keys] for w, keys in chosen.items()},
                    "made_under": {k: sorted(self.made_under.get(k, ())) for keys in chosen.values() for k in keys},
                }))
                self.sent[name] = chosen

    @property
    def inbox(self):
        return self.__dict__.setdefault("_inbox", [])

    def collect(self):
        """Take in keys. Mail from a computer we haven't heard of yet waits."""
        known = self.cards()
        ready = [p for p in self.inbox if json.loads(self.store.now[p])["body"]["about"][1] in known]
        self.inbox[:] = [p for p in self.inbox if p not in ready]
        for path in ready:
            self.receive(path)
            for key, removals in self.unseal(path)[1]["made_under"].items():
                self.made_under.setdefault(key, set(removals))

    def upload(self, folder, text, learns_during=None):
        """Publish one edit. `learns_during` is a computer whose news lands partway through."""
        self.check_for_removals()
        if learns_during:
            self.hear(learns_during)
        self.commit(folder, text)
        won, path = self.publish(folder)
        assert won
        return path
