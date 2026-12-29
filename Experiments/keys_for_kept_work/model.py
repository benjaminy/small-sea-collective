"""A throwaway model of three ways to encrypt work that people keep.

See Documentation/crypto/keys-for-kept-work.md. The encryption and signatures are real.
The store, the people and the news that passes between them are not: there is no
Hub, no network and no Git. Nothing here is meant to be reused.
"""

import copy
import hashlib
import json
import os
from dataclasses import replace

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from Experiments.keys_for_kept_work import sender_keys as group

RAW = (serialization.Encoding.Raw, serialization.PublicFormat.Raw)


class CannotOpen(Exception):
    """This computer has no key for the bytes."""


class Rejected(Exception):
    """The bytes are not what they claim to be."""


class MissingHistory(Exception):
    """An update builds on work that this computer can't get."""


class OldCopy(Exception):
    """The newest upload doesn't build on one that this computer knows about."""


class Withheld(Exception):
    """The provider didn't return something that should be there."""


def pack(value):
    return json.dumps(value, sort_keys=True).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def derive(secret, label, size=32):
    return HKDF(hashes.SHA256(), size, None, b"small-sea/model/" + label).derive(secret)


def lock(key, plaintext, context):
    nonce = os.urandom(12)
    return (nonce + AESGCM(key).encrypt(nonce, plaintext, context)).hex()


def unlock(key, locked, context):
    data = bytes.fromhex(locked)
    try:
        return AESGCM(key).decrypt(data[:12], data[12:], context)
    except InvalidTag:
        raise Rejected("altered, or locked for something else") from None


class Store:
    """The providers. They keep every byte that anyone ever sent them."""

    def __init__(self):
        self.now = {}
        self.seen = []  # (path, bytes), including writes that lost a race
        self.sent = {}  # bytes uploaded by each computer

    def put(self, who, path, data, expect=None, conditional=False):
        self.seen.append((path, data))
        self.sent[who] = self.sent.get(who, 0) + len(data)
        if conditional and self.now.get(path) != expect:
            return False
        self.now[path] = data
        return True


class Computer:
    """Common to every design: identity, signed commits, team records, folders."""

    def __init__(self, name, person, store):
        self.name, self.person, self.store = name, person, store
        self.signing = Ed25519PrivateKey.generate()
        self.receiving = X25519PrivateKey.generate()
        self.accepts = set()  # computers that this one sends its keys to
        self.records = []  # signed statements saying whose computer each one is
        self.team = None  # digest of the first record, carried by a person
        self.commits = {}
        self.heads = {}  # folder -> the commit this computer is working on
        self.dropped = set()  # computers that this one stopped accepting
        self.newest = {}  # head path -> the newest commit this computer knows of
        self.sunk = False  # gone for good: it signs and receives nothing
        self.setup()

    # --- who is who ---

    @property
    def card(self):
        """What a person carries by hand when they introduce this computer."""
        return {
            "name": self.name,
            "person": self.person,
            "signing": self.signing.public_key().public_bytes(*RAW).hex(),
            "receiving": self.receiving.public_key().public_bytes(*RAW).hex(),
        }

    def sign(self, purpose, body):
        assert not self.sunk, f"{self.name} is gone, so nothing may ask it to act"
        return self.signing.sign(pack([purpose, body])).hex()

    def record(self, card):
        body = {"about": card, "by": self.name}
        self.records.append({"body": body, "signature": self.sign("record", body)})

    def found(self):
        self.record(self.card)
        self.team = digest(pack(self.records[0]))

    def cards(self):
        """Work out whose computer each one is, from the first record onward."""
        known = {}
        for n, record in enumerate(self.records):
            body = record["body"]
            if n == 0:
                if digest(pack(record)) != self.team:
                    raise Rejected("another team's records")
                known[body["by"]] = body["about"]
            if body["by"] not in known:
                raise Rejected("a record by an unknown computer")
            self.check(known[body["by"]], "record", body, record["signature"])
            about = body["about"]
            if about["name"] in known and known[about["name"]] != about:
                raise Rejected("two different computers with one name")
            known[about["name"]] = about
        return known

    @staticmethod
    def check(card, purpose, body, signature):
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(card["signing"]))
        try:
            key.verify(bytes.fromhex(signature), pack([purpose, body]))
        except InvalidSignature:
            raise Rejected(f"not signed by {card['name']}") from None

    def learn_records(self, records):
        """Take on records this computer lacks; cards() checks the whole list."""
        before = self.records
        self.records = before + [r for r in records if r not in before]
        try:
            self.cards()
        except Rejected:
            self.records = before
            raise

    # --- commits ---

    def commit(self, folder, text, parents=None):
        if parents is None:
            parents = [self.heads[folder]] if folder in self.heads else []
        body = {"folder": folder, "text": text, "parents": sorted(parents), "by": self.name}
        made = {"body": body, "signature": self.sign("commit", body)}
        self.commits[digest(pack(made))] = made
        self.heads[folder] = digest(pack(made))
        return self.heads[folder]

    def author(self, commit_id):
        """The person who wrote a commit, checked rather than claimed."""
        made = self.commits[commit_id]
        card = self.cards().get(made["body"]["by"])
        if card is None:
            raise Rejected("a commit by an unknown computer")
        self.check(card, "commit", made["body"], made["signature"])
        return card["person"]

    def ancestry(self, commit_id):
        found, waiting = {}, [commit_id]
        while waiting:
            this = waiting.pop()
            if this not in found:
                found[this] = self.commits[this]
                waiting += found[this]["body"]["parents"]
        return found

    def take(self, commits):
        """Keep commits whose ids, authors and ancestry all check out."""
        kept = dict(self.commits)
        try:
            for commit_id, made in commits.items():
                if digest(pack(made)) != commit_id:
                    raise Rejected("a commit that doesn't match its id")
                self.commits[commit_id] = made
            for commit_id in commits:
                self.author(commit_id)
                for parent in self.commits[commit_id]["body"]["parents"]:
                    if parent not in self.commits:
                        raise MissingHistory(parent)
        except (Rejected, MissingHistory):
            self.commits = kept
            raise

    # --- uploads, shaped like Cod Sync's chain ---

    def context(self, path):
        return pack([self.team, path])

    def put_encrypted(self, path, value, **options):
        return self.store.put(
            self.name, path, self.encrypt(path, pack(value)), **options
        )

    def open_stored(self, path, data=None):
        if data is None and path not in self.store.now:
            raise Withheld(path)
        data = data or self.store.now[path]
        upload = json.loads(data)
        self.check_writer(path, upload.get("body", upload)["by"])
        return json.loads(self.decrypt(path, data))

    def check_writer(self, path, writer):
        """Our Hub makes the first check too. The second applies to heads only:

        a computer that we still accept may build on a dropped one's old upload.
        """
        card = self.cards().get(writer)
        if card is None or card["person"] != path.split("/")[0]:
            raise Rejected(f"{writer} may not write to {path}")
        if path.endswith("/head") and writer in self.dropped:
            raise Rejected(f"{writer} is no longer accepted")

    def publish(self, folder, onto="now"):
        """Upload what the last upload lacked. Return (won the race, upload path).

        `onto` is the head this computer saw, for running a race on purpose.
        """
        head_path = f"{self.person}/{folder}/head"
        seen = self.store.now.get(head_path) if onto == "now" else onto
        before, have = None, {}
        if seen is not None:
            before = self.open_stored(head_path, seen)["upload"]
            have = self.ancestry(self.open_stored(before)["head"])
        head = self.heads[folder]
        extra = {k: v for k, v in self.ancestry(head).items() if k not in have}
        path = f"{self.person}/{folder}/{os.urandom(8).hex()}"
        self.put_encrypted(path, {"head": head, "before": before, "commits": extra})
        won = self.put_encrypted(
            head_path, self.head_value(path, head), expect=seen, conditional=True
        )
        if won:
            self.newest[head_path] = head
        return won, path

    def head_value(self, path, commit):
        return {"upload": path}

    def fetch(self, person, folder):
        """Walk back from the newest upload until every commit has its parents."""
        path = self.open_stored(f"{person}/{folder}/head")["upload"]
        commits, head, wanted = {}, None, None
        while True:
            upload = self.open_stored(path)
            head = head or upload["head"]
            commits.update(upload["commits"])
            wanted = {
                p for c in commits.values() for p in c["body"]["parents"]
                if p not in commits and p not in self.commits
            }
            if head not in commits and head not in self.commits:
                wanted.add(head)
            if not wanted:
                break
            if upload["before"] is None:
                raise MissingHistory(sorted(wanted))
            path = upload["before"]
        self.take(commits)
        head_path = f"{person}/{folder}/head"
        known = self.newest.get(head_path)
        if known is not None and known not in self.ancestry(head):
            raise OldCopy(f"{head_path} doesn't build on {known}")
        self.newest[head_path] = head
        return head

    def read(self, person, folder):
        """fetch() and move to the result, as a fast-forward would."""
        self.heads[folder] = self.fetch(person, folder)
        return self.commits[self.heads[folder]]["body"]["text"]

    # --- one sealed message to one computer (stands in for X3DH) ---

    def seal(self, card, value):
        once = X25519PrivateKey.generate()
        theirs = X25519PublicKey.from_public_bytes(bytes.fromhex(card["receiving"]))
        public = once.public_key().public_bytes(*RAW).hex()
        about = [self.team, self.name, card["name"], public]
        body = {
            "about": about,
            "locked": lock(derive(once.exchange(theirs), b"seal"), pack(value), pack(about)),
        }
        sealed = {"body": body, "signature": self.sign("seal", body)}
        path = f"mail/{card['name']}/{os.urandom(8).hex()}"
        self.store.put(self.name, path, pack(sealed))
        return path

    def unseal(self, path):
        sealed = json.loads(self.store.now[path])
        body = sealed["body"]
        team, sender, receiver, public = body["about"]
        self.check(self.cards()[sender], "seal", body, sealed["signature"])
        if team != self.team or receiver != self.name:
            raise Rejected("sealed for someone else")
        shared = self.receiving.exchange(X25519PublicKey.from_public_bytes(bytes.fromhex(public)))
        return sender, json.loads(unlock(derive(shared, b"seal"), body["locked"], pack(body["about"])))

    # --- who gets this computer's keys ---

    def accept(self, newcomer, **options):
        """Admit a computer, or accept one that somebody else admitted."""
        if newcomer.team is None:  # a person carries the team's id and records across
            self.record(newcomer.card)
            newcomer.team = self.team
            newcomer.learn_records(self.records)
            newcomer.dropped |= self.dropped
        else:
            self.learn_records(newcomer.records)
            newcomer.learn_records(self.records)
        self.accepts.add(newcomer.name)
        newcomer.receive(self.seal(newcomer.card, self.welcome(newcomer, **options)))

    def stop_accepting(self, name, everyone):
        """Give a fresh key to every computer that this one still accepts."""
        self.accepts.discard(name)
        self.dropped.add(name)
        self.fresh_key()
        for other in sorted(self.accepts):
            mail = self.seal(everyone[other].card, self.newest_key())
            if not everyone[other].sunk:
                everyone[other].receive(mail)

    def stolen(self):
        """A thief's copy of everything on this computer, sharing the store."""
        thief = object.__new__(type(self))
        for name, value in vars(self).items():
            shared = name in ("store", "signing", "receiving")
            setattr(thief, name, value if shared else copy.deepcopy(value))
        return thief


class OneKeyEach(Computer):
    """B: one key for everything this computer uploads, until it drops someone.

    Borrowed from Keybase's team keys: random seeds, a separate derived key for
    each job, and each old seed locked under the next one. Changed: every
    computer has its own seeds, and signs uploads and locks with its own identity
    key, because everyone on the team holds the seeds.
    """

    lock_old_keys = True
    tells_heads = False  # also tell a newcomer the newest commit of each folder

    def setup(self):
        self.seeds = {}  # writer -> {key id: seed}
        self.mine = None
        self.fresh_key()

    @staticmethod
    def key_id(seed):
        return derive(seed, b"id", 16).hex()

    def fresh_key(self):
        seed, old = os.urandom(32), self.mine
        self.mine = self.key_id(seed)
        self.seeds.setdefault(self.name, {})[self.mine] = seed
        if old and self.lock_old_keys:
            body = {"by": self.name, "new": self.mine, "old": old}
            old_seed = self.seeds[self.name][old]
            body["locked"] = lock(derive(seed, b"lock old"), old_seed, pack([self.mine, old]))
            made = {"body": body, "signature": self.sign("old key", body)}
            self.store.put(self.name, f"keys/{self.name}/{self.mine}", pack(made))

    def newest_key(self):
        return {"seeds": {self.name: [self.seeds[self.name][self.mine].hex()]}}

    def welcome(self, newcomer):
        """My keys, and those of my person's other computers, which may be gone."""
        cards, seeds = self.cards(), {}
        for writer, held in self.seeds.items():
            if cards[writer]["person"] == self.person:
                values = list(held.values())  # oldest first
                seeds[writer] = [s.hex() for s in (values[-1:] if self.lock_old_keys else values)]
        return {"seeds": seeds, "newest": self.newest if self.tells_heads else {}}

    def receive(self, path):
        _, value = self.unseal(path)
        for head_path, head in value.get("newest", {}).items():
            self.newest.setdefault(head_path, head)
        for writer, seeds in value["seeds"].items():
            held = self.seeds.setdefault(writer, {})
            found = {}
            for seed in map(bytes.fromhex, seeds):
                found[self.key_id(seed)] = seed
                if self.lock_old_keys:
                    found = {**self.unlock_older(writer, seed, held), **found}
            self.seeds[writer] = {**held, **{k: v for k, v in found.items() if k not in held}}

    def unlock_older(self, writer, seed, held=()):
        older = {}
        while (path := f"keys/{writer}/{self.key_id(seed)}") in self.store.now:
            made = json.loads(self.store.now[path])
            body = made["body"]
            self.check(self.cards()[writer], "old key", body, made["signature"])
            if body["by"] != writer or body["new"] != self.key_id(seed):
                raise Rejected("an old key locked for something else")
            if body["old"] in held:
                break
            seed = unlock(derive(seed, b"lock old"), body["locked"], pack([body["new"], body["old"]]))
            if self.key_id(seed) != body["old"]:
                raise Rejected("a false old key")
            older = {body["old"]: seed, **older}
        return older

    def encrypt(self, path, plaintext):
        body = {"by": self.name, "key": self.mine, "context": digest(self.context(path))}
        key = derive(self.seeds[self.name][self.mine], b"content")
        body["locked"] = lock(key, plaintext, pack([body["by"], body["key"], body["context"]]))
        return pack({"body": body, "signature": self.sign("upload", body)})

    def decrypt(self, path, data):
        made = json.loads(data)
        body = made["body"]
        if body["context"] != digest(self.context(path)):
            raise Rejected("uploaded for another place")
        self.check(self.cards()[body["by"]], "upload", body, made["signature"])
        seed = self.seeds.get(body["by"], {}).get(body["key"])
        if seed is None:
            raise CannotOpen(f"no key from {body['by']}")
        about = pack([body["by"], body["key"], body["context"]])
        return unlock(derive(seed, b"content"), body["locked"], about)

    def keys_kept(self):
        return sum(len(held) for held in self.seeds.values())


class OneKeyEachListed(OneKeyEach):
    """B without locks: a newcomer receives the list of old seeds.

    p2panda hands over a whole bundle like this for a group's keys.
    """

    lock_old_keys = False


class OneKeyEachListedWithHeads(OneKeyEachListed):
    tells_heads = True


class Snapshot(Computer):
    """E: Sender Keys for daily uploads, and one snapshot for each newcomer.

    Borrowed from Signal's linked-device transfer. Changed: the newcomer may be
    another person, so commits keep their authors' signatures.
    The Sender Keys are our own Cuttlefish code, and like our Hub, each computer
    keeps the message keys that it has used.
    """

    def setup(self):
        self.senders = {}  # (writer, chain id) -> record
        self.vouched = {}  # digest of a stored upload -> what a snapshot said it holds
        self.mine = None
        self.fresh_key()

    def fresh_key(self):
        record, _ = group.create_sender_key(b"team", self.name.encode())
        self.mine = (self.name, record.chain_id.hex())
        self.senders[self.mine] = record

    def newest_key(self):
        r = self.senders[self.mine]
        return {"chain": [r.chain_id.hex(), r.chain_key.hex(), r.iteration, r.signing_public_key.hex()]}

    def open_stored(self, path, data=None):
        """Fall back on a snapshot's word for an upload this computer can't open.

        Without this, a newcomer can read the history but can't tell which
        stored upload it matches, so it can't publish on top of that upload.
        """
        if data is None and path not in self.store.now:
            raise Withheld(path)
        data = data or self.store.now[path]
        try:
            return super().open_stored(path, data)
        except CannotOpen:
            if digest(data) not in self.vouched:
                raise
            return self.vouched[digest(data)]

    def vouch(self):
        said = {}
        for path, data in self.store.now.items():
            if path.endswith("/head"):
                try:
                    at = self.open_stored(path)
                    head = self.open_stored(at["upload"])["head"]
                except CannotOpen:
                    continue
                if head in self.commits:
                    said[digest(data)] = at
                    upload = {"head": head, "before": None, "commits": {}}
                    said[digest(self.store.now[at["upload"]])] = upload
        return said

    def welcome(self, newcomer, snapshot=True):
        value = self.newest_key()
        if snapshot:
            commits = {}
            for head in self.heads.values():
                commits.update(self.ancestry(head))
            key, path = os.urandom(32), f"snapshots/{os.urandom(8).hex()}"
            body = {"by": self.name, "for": newcomer.name}
            contents = pack({
                "heads": self.heads, "commits": commits,
                "vouched": self.vouch(), "newest": self.newest,
            })
            body["locked"] = lock(key, contents, pack([self.context(path).hex(), body["by"], body["for"]]))
            made = {"body": body, "signature": self.sign("snapshot", body)}
            self.store.put(self.name, path, pack(made))
            value["snapshot"] = [path, key.hex()]
        return value

    def receive(self, path):
        sender, value = self.unseal(path)
        chain_id, chain_key, iteration, public = value["chain"]
        self.senders.setdefault((sender, chain_id), group.process_sender_key_distribution(
            group.SenderKeyDistributionMessage(
                b"team", sender.encode(), bytes.fromhex(chain_id), iteration,
                bytes.fromhex(chain_key), bytes.fromhex(public),
            )
        ))
        if "snapshot" in value:
            at, key = value["snapshot"]
            made = json.loads(self.store.now[at])
            body = made["body"]
            self.check(self.cards()[sender], "snapshot", body, made["signature"])
            about = pack([self.context(at).hex(), sender, self.name])
            contents = json.loads(unlock(bytes.fromhex(key), body["locked"], about))
            self.take(contents["commits"])
            self.vouched.update(contents["vouched"])
            for head_path, head in contents["newest"].items():
                if head in self.commits:
                    self.newest.setdefault(head_path, head)
            for folder, head in contents["heads"].items():
                self.heads.setdefault(folder, head)

    def encrypt(self, path, plaintext):
        before = self.senders[self.mine]
        after, m = group.group_encrypt(b"team", before, plaintext, self.context(path))
        kept = {**after.skipped_message_keys, m.iteration: group._derive_message_key(before.chain_key)}
        self.senders[self.mine] = replace(after, skipped_message_keys=kept)
        return pack({
            "by": self.name, "chain": m.sender_chain_id.hex(), "n": m.iteration,
            "context": m.context.hex(), "iv": m.iv.hex(),
            "locked": m.ciphertext.hex(), "signature": m.signature.hex(),
        })

    def decrypt(self, path, data):
        made = json.loads(data)
        record = self.senders.get((made["by"], made["chain"]))
        if record is None:
            raise CannotOpen(f"no key from {made['by']}")
        m = group.GroupMessage(
            made["by"].encode(), bytes.fromhex(made["chain"]), made["n"],
            bytes.fromhex(made["context"]), bytes.fromhex(made["iv"]),
            bytes.fromhex(made["locked"]), bytes.fromhex(made["signature"]),
        )
        try:
            after, plaintext = group.group_decrypt(m, record, self.context(path))
        except group.MessageKeyUnavailable:
            raise CannotOpen(f"uploaded before {made['by']} gave its key") from None
        except (InvalidSignature, InvalidTag, ValueError) as error:
            raise Rejected(repr(error)) from None
        # Put back the key just used, as our Hub does, so it can be read again.
        kept = dict(after.skipped_message_keys)
        if m.iteration in record.skipped_message_keys:
            kept[m.iteration] = record.skipped_message_keys[m.iteration]
        else:
            chain_key = record.chain_key
            for _ in range(record.iteration, m.iteration):
                chain_key = group._advance_chain_key(chain_key)
            kept[m.iteration] = group._derive_message_key(chain_key)
        self.senders[made["by"], made["chain"]] = replace(after, skipped_message_keys=kept)
        return plaintext

    def keys_kept(self):
        return sum(1 + len(r.skipped_message_keys) for r in self.senders.values())
