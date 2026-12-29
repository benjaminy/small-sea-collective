"""Alice's phone is gone for good. Her laptop invites Bob, and he should read everything at once.

Each computer has its own in-process Hub, Manager and Files. Storage is local MinIO.
See README.md for what should happen, and what used to.
"""

import functools
import inspect
import json
import threading
import traceback
from dataclasses import dataclass, field
from types import SimpleNamespace

import anyio
import boto3
import httpx
import pytest
from cod_sync.format import decode_link
from cod_sync.repo import Repo
from small_sea_client.client import SmallSeaSession
from small_sea_manager import provisioning
from small_sea_manager.manager import TeamManager
from ssc_files import files, sync
from test_files_two_device_capstone import FILES_APP, TEAM, _Device, _git_head, _two_devices_until_b_has_files
from test_support import accept_and_export, minio_server_gen  # noqa: F401  (pytest fixture)

PHONES, LAPTOPS, ONE_PARENT, TWO_PARENTS = "plans", "harvest", "race-one-parent", "race-two-parents"
RACES = (ONE_PARENT, TWO_PARENTS)

# What should work but doesn't yet, and the message that says why. The test fails if anything else
# goes wrong, and also if one of these starts to work, so delete each line when it does.
# Both messages are about keys: Bob has none for the phone, and the laptop's starts too late.
NO_KEY, KEY_STARTS_LATER = "Missing sender key for device key", "No skipped key for iteration"
NOT_YET = {
    "Bob reads the list of folders at once": KEY_STARTS_LATER,
    f"Bob reads {PHONES} at once": NO_KEY,
    f"Bob reads {LAPTOPS} at once": KEY_STARTS_LATER,
    f"Bob reads {ONE_PARENT} at once": KEY_STARTS_LATER,
    f"Bob reads {TWO_PARENTS} at once": KEY_STARTS_LATER,
    f"Bob can open the losing upload in {ONE_PARENT}": KEY_STARTS_LATER,
    f"Bob can open the losing upload in {TWO_PARENTS}": KEY_STARTS_LATER,
}


def run(function, *args, **kwargs):
    return anyio.run(functools.partial(function, *args, **kwargs))


@dataclass
class Computer:
    """One person's computer, with the calls that person would make through Files."""

    device: _Device
    person: str
    manager: TeamManager
    monkeypatch: object
    context: object = None
    folders: dict = field(default_factory=dict)

    def use(self):
        """Files keeps its settings per user, so point it at this computer before each call."""
        self.device.use_files()
        self.monkeypatch.setattr(sync, "commit_signer", self.device.signer)

    @property
    def me(self):
        return self.device.files_root, self.person, TEAM

    def files(self, function, *args, **kwargs):
        self.use()
        return run(function, *self.me, *args, _http_client=self.device.http, **kwargs)

    def signer(self):
        self.use()
        return run(self.device.signer, TEAM, _http_client=self.device.http)

    def login(self):
        self.use()
        login = run(sync.login_team, self.device.files_root, TEAM, self.person, _http_client=self.device.http)
        self.context = files.materialization_context_from_session_info(login.session_info)

    def check_out(self, niche):
        self.folders[niche] = self.device.root / f"checkout-{niche}"
        files.add_checkout(self.device.files_root, self.person, self.context, niche, str(self.folders[niche]))

    def create(self, niche):
        files.create_niche(self.device.files_root, self.person, self.context, niche, signer=self.signer())
        self.check_out(niche)

    def edit(self, niche, text):
        folder = self.folders[niche]
        (folder / "beds.txt").write_text(text)
        files.publish(self.device.files_root, self.person, self.context, niche, str(folder),
                      message=text.strip(), signer=self.signer())
        return self.head(niche)

    def push(self, niche):
        self.files(sync.push_via_hub, niche)

    def pull_own(self, niche):
        """Take in what this person's other computer uploaded."""
        self.files(sync.fetch_self_via_hub, niche)
        if niche not in self.folders:
            self.check_out(niche)
        self.files(sync.merge_self, niche)

    def git_dir(self, niche):
        return files._niche_git_dir(self.device.files_root, self.context, niche)

    def head(self, niche):
        return _git_head(self.git_dir(niche))

    def niches(self):
        return {n["name"] for n in files.list_niches(self.device.files_root, self.person, self.context)}

    def read_core_from(self, teammate):
        run(self.manager.fetch_teammate_core, TEAM, teammate)
        results = self.manager.integrate_core_sources(TEAM)
        # A refusal is reported, not raised. No result means that there was nothing to take in.
        if not results or any(r["outcome"] == "refused" or r["code"] for r in results):
            raise RuntimeError(f"Core was not taken in: {results}")

    def teammate_store(self, teammate, niche):
        """Run one read of a teammate's folder through this computer's Hub."""
        self.use()

        async def with_store(read):
            async with sync.hub_http(_http_client=self.device.http) as http:
                session = SmallSeaSession(http, sync.cached_session_token(TEAM))
                store = (sync.make_peer_registry_remote(teammate, session) if niche is None
                         else sync.make_peer_niche_remote(niche, teammate, session))
                return await read(store)

        return functools.partial(run, with_store)


class Cloud:
    """What the storage provider itself can see."""

    def __init__(self, minio):
        self.endpoint = minio["endpoint"]
        self.s3 = boto3.client("s3", endpoint_url=minio["endpoint"], aws_access_key_id=minio["access_key"],
                               aws_secret_access_key=minio["secret_key"], region_name="us-east-1")

    def etags(self, name="latest-link.yaml"):
        return {f"{b['Name']}/{o['Key']}": o["ETag"]
                for b in self.s3.list_buckets()["Buckets"]
                for o in self.s3.list_objects_v2(Bucket=b["Name"]).get("Contents", [])
                if o["Key"].endswith(name)}

    def anyone_can_fetch(self, prefix):
        (key,) = [k for k in self.etags() if k.endswith(f"/{prefix}latest-link.yaml")]
        return httpx.get(f"{self.endpoint}/{key}").status_code == 200


def outcome(call):
    try:
        return "yes", call()
    except Exception as error:  # Every failure is a result here.
        inner = getattr(error, "niche_error", None) or error
        return f"no: {type(inner).__name__}: {str(inner)[:160]}", None


def what_can_they_do(reader, writer_id, niche, cloud):
    """Fetch, open, check and use one folder (or the registry, if niche is None), each on its own."""
    prefix = sync.registry_path_prefix() if niche is None else sync.niche_path_prefix(niche)
    row = {"writer": writer_id, "fetch": "yes" if cloud.anyone_can_fetch(prefix) else "no"}
    in_store = reader.teammate_store(writer_id, niche)

    async def open_latest(store):
        data, _etag = await store.get_latest_link()
        link = decode_link(data)
        await store.download_bundle(link.bundle_id, str(reader.device.root / "probe.bundle"))
        return link

    row["open"], link = outcome(lambda: in_store(open_latest))
    if link is None:
        return row
    row["whole history in one upload"] = link.previous is None
    signer = reader.signer()
    args = reader.device.files_root, reader.person, reader.context
    if niche is None:
        fetch = lambda store: files.fetch_registry(*args, writer_id, store, signer=signer)  # noqa: E731
    else:
        fetch = lambda store: files.fetch_niche(*args, niche, writer_id, store, signer=signer)  # noqa: E731
    row["check"], fetched = outcome(lambda: in_store(fetch))
    if fetched is None:
        return row
    git_dir = files._registry_git_dir(reader.device.files_root, reader.context) if niche is None else reader.git_dir(niche)
    verdicts = run(signer.verify, git_dir, fetched.sha)["commits"]
    row["commits"] = [(v["commit"], v["result"], v["teammate_id"]) for v in verdicts]
    if niche is None:
        row["use"], _ = outcome(lambda: run(files.merge_registry, *args, writer_id, signer=signer))
        return row
    if niche not in reader.folders:
        reader.check_out(niche)
    row["use"], _ = outcome(lambda: run(files.merge_niche, *args, niche, writer_id, signer=signer))
    row["text"] = (reader.folders[niche] / "beds.txt").read_text()
    return row


def lose_a_race(loser, winner, niche):
    """Let the winner publish after the loser has uploaded its bundle and link. Return the losing link."""
    lost = {}
    backend = loser.device.backend
    real_upload = backend.upload_to_cloud

    def upload(session_hex, path, data, expected_etag=None):
        if path == f"{sync.niche_path_prefix(niche)}latest-link.yaml" and not lost:
            lost["link"] = decode_link(data)
            other = threading.Thread(target=winner.push, args=(niche,))
            other.start()
            other.join()
        return real_upload(session_hex, path, data, expected_etag=expected_etag)

    with loser.monkeypatch.context() as patch:
        patch.setattr(backend, "upload_to_cloud", upload)
        with pytest.raises(sync.PushConflictError):
            loser.push(niche)
    return lost["link"]


def resolve(laptop, niche, parents, winning):
    """Publish the winner's files under a commit with exactly these parents."""
    git_dir, folder = laptop.git_dir(niche), laptop.folders[niche]
    signer = laptop.signer()
    repo = Repo(git_dir, folder, env=signer.env)
    message = signer.message("Keep the phone's wording", files.MERGE_PURPOSE)
    resolved = repo.commit_tree(repo.resolve_ref(f"{winning}^{{tree}}"), parents, message)
    repo._run(["update-ref", "refs/heads/main", resolved])
    repo._run_wt(["reset", "--hard", resolved], method_name="reset")
    laptop.push(niche)
    return resolved


def join(name, inviter, tmp_path, monkeypatch, minio_server_gen):
    """Someone with no keys accepts an invitation from this computer and signs in to Files."""
    minio = minio_server_gen()
    device = _Device(name, tmp_path / f"device-{name}", monkeypatch)
    manager = TeamManager(device.root, provisioning.create_new_participant(device.root, name), _http_client=device.http)
    manager.add_cloud_storage(protocol="s3", url=minio["endpoint"],
                              access_key=minio["access_key"], secret_key=minio["secret_key"])
    manager.register_app_for_participant(FILES_APP)
    # A computer that has never invited anyone may not have announced where its Core is stored.
    assert run(inviter.manager.reconcile_team_route, TEAM)["route"] == "ready"
    invitation = inviter.manager.create_invitation(TEAM, invitee_label=name)
    run(inviter.manager.push_team, TEAM)
    report = inviter.manager.complete_invitation_acceptance(TEAM, accept_and_export(manager, invitation))
    assert manager.import_admission_package(TEAM, report["admission_package"])
    run(inviter.manager.push_team, TEAM)
    person = Computer(device, manager.participant_hex, manager, monkeypatch)
    assert run(manager.reconcile_team_route, TEAM)["route"] == "ready"
    assert run(manager.reconcile_team_route, TEAM, app_name=FILES_APP)["route"] == "ready"
    person.login()
    return person


def test_the_laptop_invites_bob_after_the_phone_is_lost(tmp_path, monkeypatch, minio_server_gen):
    # The borrowed setup inspects the stack at every database open, and uses only the frames.
    # Looking up each frame's source file as well would take most of the run.
    monkeypatch.setattr(inspect, "stack", lambda: [SimpleNamespace(frame=f) for f, _line in traceback.walk_stack(None)])
    report = {}
    linked = _two_devices_until_b_has_files(tmp_path, monkeypatch, minio_server_gen)
    cloud = Cloud(linked.minio)
    phone = Computer(linked.a, linked.alice_hex, linked.manager_a, monkeypatch, linked.ctx_a, {PHONES: linked.checkout_a})
    laptop = Computer(linked.b, linked.alice_hex, linked.manager_b, monkeypatch, linked.ctx_b, {PHONES: linked.checkout_b})
    alice_id = phone.manager.get_team(TEAM)["self_in_team"]

    def settle(*computers):
        for _ in range(2):
            for c in computers:
                if c.person == linked.alice_hex:
                    c.last_exchange = run(c.manager.exchange_core_with_own_devices, TEAM)
                c.device.watcher_pass()

    # 1. The phone and laptop work together, and Carol joins early.
    settle(laptop, phone)
    carol = join("Carol", phone, tmp_path, monkeypatch, minio_server_gen)
    settle(phone, laptop, carol)
    carol.read_core_from(alice_id)

    for niche in (LAPTOPS, *RACES):
        phone.create(niche)
        phone.edit(niche, f"{niche}: the phone starts\n")
        phone.push(niche)
        laptop.pull_own(niche)
    laptop.edit(PHONES, "plans: the laptop adds before the key change\n")
    laptop.push(PHONES)
    phone.pull_own(PHONES)
    settle(phone, laptop, carol)

    for c in (phone, laptop):
        provisioning.rotate_team_sender_key(c.device.root, c.person, TEAM)
    settle(phone, laptop, carol)

    phone.edit(PHONES, "plans: the phone's last word\n")
    phone.push(PHONES)
    laptop.pull_own(PHONES)
    laptop.edit(LAPTOPS, "harvest: the laptop's last word\n")
    laptop.push(LAPTOPS)

    lost = {}
    for niche in RACES:
        winning = phone.edit(niche, f"{niche}: agreed wording\n")
        losing = laptop.edit(niche, f"{niche}: discarded wording\n")
        lost[niche] = lose_a_race(laptop, phone, niche), losing
        parents = [winning] if niche == ONE_PARENT else [winning, losing]
        resolve(laptop, niche, parents, winning)

    # The laptop uploads the registry last.
    laptop.create("notes")
    laptop.edit("notes", "notes: the laptop's\n")
    laptop.push("notes")
    settle(phone, laptop, carol)
    carol.read_core_from(alice_id)

    last_writer = {}
    for device, _bucket, key, _body in linked.spy.puts:
        if key.endswith("latest-link.yaml") and key != "latest-link.yaml":
            last_writer[key] = {"A": "phone", "B": "laptop"}[device]
    report["last writer"] = last_writer

    folders = (None, PHONES, LAPTOPS, *RACES)
    report["Carol before"] = {str(n): what_can_they_do(carol, alice_id, n, cloud) for n in folders}

    # 2. The phone goes away for good.
    phone.device.http.close()
    phone.device.root.rename(tmp_path / "lake")
    (tmp_path / "device-a-files").rename(tmp_path / "lake-files")

    # 3. The laptop admits Bob, and he reads everything before anyone edits or pushes a folder.
    puts_before = len(linked.spy.puts)
    bob = join("Bob", laptop, tmp_path, monkeypatch, minio_server_gen)
    for _ in range(2):
        laptop.device.watcher_pass()
        bob.device.watcher_pass()
    report["Bob reads Core"] = outcome(lambda: bob.read_core_from(alice_id))[0]
    report["Bob at once"] = {str(n): what_can_they_do(bob, alice_id, n, cloud) for n in folders}
    report["Bob at once"]["None"]["names"] = sorted(bob.niches())
    puts = sorted({key for _device, _bucket, key, _body in linked.spy.puts[puts_before:]})
    of_folders = ("niches/", sync.registry_path_prefix())
    report["folder uploads while Bob joined and read"] = [key for key in puts if key.startswith(of_folders)]
    report["other uploads while Bob joined and read"] = [key for key in puts if not key.startswith(of_folders)]

    for who, reader in (("Bob", bob), ("Carol", carol)):
        for niche in RACES:
            link, _losing = lost[niche]

            async def open_loser(store):
                await store.download_bundle(link.bundle_id, str(reader.device.root / "loser.bundle"))

            report[f"{who} opens the losing upload in {niche}"] = outcome(
                lambda: reader.teammate_store(alice_id, niche)(open_loser))[0]

    # 4. Work goes on. The laptop edits the phone's folder.
    laptop.edit(PHONES, "plans: the laptop carries on\n")
    laptop.push(PHONES)
    report["Bob later"] = {str(n): what_can_they_do(bob, alice_id, n, cloud) for n in folders}
    report["Bob later"]["None"]["names"] = sorted(bob.niches())
    for who, reader in (("Bob", bob), ("Carol", carol)):
        report[f"{who} has the losing commit"] = [
            niche for niche in RACES if Repo(reader.git_dir(niche)).has_commit(lost[niche][1])]

    # 5. Bob publishes, and the laptop reads it.
    (bob_id,) = {t["id"] for t in laptop.manager.list_teammates(TEAM) if t["display_name"] == "Bob"}
    bobs_commit = bob.edit(LAPTOPS, "harvest: Bob's first edit\n")
    bob.push(LAPTOPS)
    run(bob.manager.push_team, TEAM)
    for _ in range(2):
        bob.device.watcher_pass()
        laptop.device.watcher_pass()
    report["laptop reads Bob's Core"] = outcome(lambda: laptop.read_core_from(bob_id))[0]
    report["laptop reads Bob's folder"] = outcome(lambda: laptop.files(sync.pull_via_hub, LAPTOPS, bob_id))[0]
    report["who the laptop says wrote Bob's edit"] = [
        (v["result"], v["teammate_id"]) for v in run(laptop.signer().verify, laptop.git_dir(LAPTOPS), bobs_commit)["commits"]
        if v["commit"] == bobs_commit]
    report["laptop's copy"] = (laptop.folders[LAPTOPS] / "beds.txt").read_text()

    # 6. Carol still can.
    carol.device.watcher_pass()
    report["Carol reads Core"] = outcome(lambda: carol.read_core_from(alice_id))[0]
    report["Carol after"] = {str(n): what_can_they_do(carol, alice_id, n, cloud) for n in folders}

    print(json.dumps(report, indent=1, default=str))

    # The story went as planned: the phone wrote last in one folder, and Carol could read them all.
    assert last_writer.pop("niches/plans/latest-link.yaml") == "phone" and set(last_writer.values()) == {"laptop"}
    assert all(works(row) for row in report["Carol before"].values())

    failed = {}

    def check(claim, ok, got):
        if not ok:
            failed[claim] = str(got)

    check("Bob reads Core", report["Bob reads Core"] == "yes", report["Bob reads Core"])
    at_once = {PHONES: "plans: the phone's last word\n", LAPTOPS: "harvest: the laptop's last word\n",
               **{niche: f"{niche}: agreed wording\n" for niche in RACES}}
    for when, words in (("at once", at_once), ("later", {**at_once, PHONES: "plans: the laptop carries on\n"})):
        row = report[f"Bob {when}"]["None"]
        check(f"Bob reads the list of folders {when}", works(row) and {*words, "notes"} <= set(row["names"]), row)
        for niche in folders[1:]:
            row = report[f"Bob {when}"][niche]
            check(f"Bob reads {niche} {when}", works(row) and row["text"] == words[niche], row)
    again = report["folder uploads while Bob joined and read"]
    check("nobody uploads any part of a folder for Bob's sake", not again, again)
    for niche in RACES:
        for who in ("Bob", "Carol"):
            opened = report[f"{who} opens the losing upload in {niche}"]
            check(f"{who} can open the losing upload in {niche}", opened == "yes", opened)
    for who in ("Bob", "Carol"):
        got = report[f"{who} has the losing commit"]
        check(f"{who} has the losing commit only where history names it", got == [TWO_PARENTS], got)
    for claim in ("laptop reads Bob's Core", "laptop reads Bob's folder", "Carol reads Core"):
        check(claim, report[claim] == "yes", report[claim])
    check("the laptop has Bob's edit", report["laptop's copy"] == "harvest: Bob's first edit\n", report["laptop's copy"])
    wrote = report["who the laptop says wrote Bob's edit"]
    check("the laptop knows that Bob wrote it", wrote == [("authorized", bob_id)], wrote)
    for name, row in report["Carol after"].items():
        check(f"Carol reads {name} after", works(row), row)

    assert failed.keys() == NOT_YET.keys(), failed
    for claim, why in NOT_YET.items():
        assert why in failed[claim], (claim, failed[claim])


def works(row):
    """Every step succeeded, and the reader's Hub says that the folder's owner wrote every commit.

    That is who signed the commits. The Hub also checks who uploaded the files, and nobody
    in this story tries to fool it, so passing here doesn't show that it would notice.
    """
    return ([row.get(k) for k in ("fetch", "open", "check", "use")] == ["yes"] * 4 and bool(row["commits"])
            and all((result, who) == ("authorized", row["writer"]) for _commit, result, who in row["commits"]))
