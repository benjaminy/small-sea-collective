"""Alice removes Bob from her phone while her laptop is asleep and Carol hasn't heard.

What each person can open afterwards depends on which computers have heard.
See README.md for what should happen.
"""

import functools
import inspect
import json
import traceback
from types import SimpleNamespace

import pytest
from cod_sync.format import decode_link
from ssc_files import sync
from test_files_two_device_capstone import TEAM, _two_devices_until_b_has_files
from test_lost_writer import Cloud, Computer, join, outcome, run
from test_support import minio_server_gen  # noqa: F401  (pytest fixture)

PLANS, HARVEST, SHED, CAROLS = "plans", "harvest", "shed", "carols"


def can_open(reader, writer_id, niche):
    """Can this person's Hub open the newest link and the bundle that it names?"""
    async def read(store):
        data, _etag = await store.get_latest_link()
        await store.download_bundle(decode_link(data).bundle_id, str(reader.device.root / "probe.bundle"))

    return outcome(lambda: reader.teammate_store(writer_id, niche)(read))[0]


def take_in_first(reader, writer_id, niche):
    """Fetch a teammate's folder that this computer doesn't have yet."""
    reader.files(sync.fetch_via_hub, niche, writer_id)
    reader.check_out(niche)
    reader.files(sync.merge_via_hub, niche, writer_id)


def verdict(reader, niche, commit):
    """What this person's Hub says about who wrote a commit, and whether to ask first."""
    commits = run(reader.signer().verify, reader.git_dir(niche), commit)["commits"]
    return next((v["result"], v["teammate_id"]) for v in commits if v["commit"] == commit)


def asks_about(call):
    """The commits by a removed teammate that Files wants this person to decide about first."""
    with pytest.raises(sync.UnauthorizedHistoryError) as stopped:
        call()
    return stopped.value.waiting


def accept(reader, commits):
    """Answer yes, as the button on the Files web page would."""
    reader.use()
    run(sync.accept_commits, TEAM, [c["commit"] for c in commits], _http_client=reader.device.http)


def push_and_run_before_the_link(writer, niche, action):
    """Push a folder, and do something after its bundle is uploaded and before its link is."""
    backend, done = writer.device.backend, []
    real_upload = backend.upload_to_cloud

    def upload(session_hex, path, data, expected_etag=None):
        if path == f"{sync.niche_path_prefix(writer.ids[niche])}latest-link.yaml" and not done:
            done.append(True)
            action()
        return real_upload(session_hex, path, data, expected_etag=expected_etag)

    with writer.monkeypatch.context() as patch:
        patch.setattr(backend, "upload_to_cloud", upload)
        writer.push(niche)
    assert done


def test_alice_removes_bob(tmp_path, monkeypatch, minio_server_gen):
    monkeypatch.setattr(inspect, "stack", lambda: [SimpleNamespace(frame=f) for f, _line in traceback.walk_stack(None)])
    linked = _two_devices_until_b_has_files(tmp_path, monkeypatch, minio_server_gen)
    cloud = Cloud(linked.minio)
    phone = Computer(linked.a, linked.alice_hex, linked.manager_a, monkeypatch, linked.ctx_a, {PLANS: linked.checkout_a})
    laptop = Computer(linked.b, linked.alice_hex, linked.manager_b, monkeypatch, linked.ctx_b, {PLANS: linked.checkout_b})
    alice_id = phone.manager.get_team(TEAM)["self_in_team"]
    got, expected = {}, {}

    def see(what, result, should):
        got[what], expected[what] = result, should
        print(("  " if matches(result, should) else "! ") + f"{what}: {result}", flush=True)

    def watch(*computers):
        for _ in range(2):
            for c in computers:
                c.device.watcher_pass()

    def alices_exchange(*computers):
        for _ in range(2):
            for c in computers:
                run(c.manager.exchange_core_with_own_devices, TEAM)
                c.device.watcher_pass()

    # 1. Carol is on the team, and the laptop has uploaded something. Then the laptop goes to sleep.
    alices_exchange(laptop, phone)
    carol = join("Carol", phone, tmp_path, monkeypatch, minio_server_gen)
    watch(phone, carol)
    alices_exchange(phone, laptop)
    laptop.create(SHED)
    laptop.edit(SHED, "shed: before Bob\n")
    laptop.push(SHED)
    alices_exchange(laptop, phone)

    # 2. The phone invites Bob. He reads everything, and the phone and Carol take in his first edit.
    bob = join("Bob", phone, tmp_path, monkeypatch, minio_server_gen)
    bob_id = next(t["id"] for t in phone.manager.list_teammates(TEAM) if t["display_name"] == "Bob")
    carol_id = next(t["id"] for t in phone.manager.list_teammates(TEAM) if t["display_name"] == "Carol")
    watch(phone, bob)
    bob.read_core_from(alice_id)
    carol.read_core_from(alice_id)
    run(carol.manager.push_team, TEAM)
    run(bob.manager.push_team, TEAM)
    watch(carol, phone, bob)
    phone.read_core_from(bob_id)
    phone.read_core_from(carol_id)
    bob.read_core_from(carol_id)
    see("Bob opens the laptop's folder, thanks to the phone", can_open(bob, alice_id, SHED), "yes")

    for person in (bob, carol):  # each needs the list of folders before adding to it
        take_in_first(person, alice_id, SHED)
    bob.create(HARVEST)
    early = bob.edit(HARVEST, "harvest: Bob, while on the team\n")
    bob.push(HARVEST)
    run(bob.manager.push_team, TEAM)  # his first edit gave his Files a signing key, which others learn from Core
    watch(bob, phone)
    phone.read_core_from(bob_id)
    take_in_first(phone, bob_id, HARVEST)
    see("the phone accepts Bob's early edit", verdict(phone, HARVEST, early), ("authorized", bob_id))

    # 3. The phone is uploading when Alice removes Bob: the bundle is up, and the link isn't.
    links = lambda niche: {k: v for k, v in cloud.etags().items() if f"niches/{phone.ids[niche]}/" in k}  # noqa: E731
    before = links(PLANS)
    phone.edit(PLANS, "plans: uploaded as Bob left\n")
    push_and_run_before_the_link(phone, PLANS, lambda: phone.manager.remove_teammate(TEAM, bob_id))
    assert links(PLANS) != before
    see("Bob opens the upload that finished after his removal", can_open(bob, alice_id, PLANS), "Missing upload key")
    watch(phone, carol, bob)
    see("Carol opens it, though its two halves have different keys", can_open(carol, alice_id, PLANS), "yes")
    see("Bob still can't, after every Hub has looked", can_open(bob, alice_id, PLANS), "Missing upload key")

    # 4. The laptop wakes. Its Hub collects the phone's new key, which it needs before it can push,
    #    but not the news about Bob, which only its Manager reads. It never knew that he had joined.
    watch(laptop)
    laptop.edit(SHED, "shed: before the laptop heard\n")
    before = links(SHED)
    see("the laptop's push stops at the list of folders, which Bob has added to",
        outcome(lambda: laptop.push(SHED))[0], "signing key has no delegation")
    assert links(SHED) != before  # the folder itself went up first
    see("Bob opens what the laptop uploads before it hears", can_open(bob, alice_id, SHED), "yes")
    run(phone.manager.push_team, TEAM)
    alices_exchange(laptop, phone)
    laptop.edit(SHED, "shed: after the laptop heard\n")
    asked = asks_about(lambda: laptop.push(SHED))
    see("the laptop asks about Bob's early change to the list, though the phone took it in",
        [c["teammate_id"] for c in asked], [bob_id])
    accept(laptop, asked)
    laptop.edit(SHED, "shed: after Alice answered\n")
    laptop.push(SHED)
    alices_exchange(laptop, phone)
    watch(carol, bob)
    see("Bob opens what the laptop uploads after it hears", can_open(bob, alice_id, SHED), "Missing upload key")
    see("Carol opens it", can_open(carol, alice_id, SHED), "yes")

    # 5. Carol hasn't heard, so she goes on sharing with Bob until she reads Alice's Core.
    carol.create(CAROLS)
    carol.edit(CAROLS, "carols: before she heard\n")
    carol.push(CAROLS)
    watch(carol, bob, phone)
    see("Bob opens what Carol uploads before she hears", can_open(bob, carol_id, CAROLS), "yes")
    carol.read_core_from(alice_id)
    carol.edit(CAROLS, "carols: after she heard\n")
    carol.push(CAROLS)
    watch(carol, bob, phone)
    see("Bob opens what Carol uploads after she hears", can_open(bob, carol_id, CAROLS), "Missing upload key")
    see("the phone opens it", can_open(phone, carol_id, CAROLS), "yes")

    # 6. Bob goes on working. His uploads can be read, and nothing new in them is accepted without asking.
    see("the phone opens Bob's old upload", can_open(phone, bob_id, HARVEST), "yes")
    # The laptop first heard of Bob after he was gone, but he had left his keys for it.
    alices_exchange(laptop, phone)
    see("the laptop opens Bob's old upload", can_open(laptop, bob_id, HARVEST), "yes")
    late = bob.edit(HARVEST, "harvest: Bob, after his removal\n")
    bob.push(HARVEST)
    see("the phone opens Bob's late upload", can_open(phone, bob_id, HARVEST), "yes")
    asked = asks_about(lambda: phone.files(sync.pull_via_hub, HARVEST, bob_id))
    see("the phone asks before taking it in", [c["commit"] for c in asked], [late])
    see("the phone asks about Bob's late edit", verdict(phone, HARVEST, late), ("needs_decision", bob_id))
    see("the phone still accepts his early one", verdict(phone, HARVEST, early), ("authorized", bob_id))
    see("the phone's copy", (phone.folders[HARVEST] / "beds.txt").read_text(), "harvest: Bob, while on the team\n")
    see("the laptop opens Bob's late upload", can_open(laptop, bob_id, HARVEST), "yes")
    asked = asks_about(lambda: laptop.files(sync.fetch_via_hub, HARVEST, bob_id))
    see("the laptop asks about both of his edits", {early, late} <= {c["commit"] for c in asked}, True)

    print(json.dumps(got, indent=1, default=str))
    assert {k: v for k, v in got.items() if not matches(v, expected[k])} == {}


def matches(result, should):
    return should in result if isinstance(should, str) and isinstance(result, str) else result == should
