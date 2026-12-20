"""Run the existing controller's story against a mailbox of sealed spine bundles."""

from functools import partial
from types import SimpleNamespace

import pytest
from Crypto.PublicKey import ECC
from small_sea_manager.spine import device, encoding, scenario, verify
from small_sea_manager.spine.device import Device, Refused
from small_sea_manager.spine.scenario import KEY, SEEDS, Scenario

from Experiments.encrypted_spine.delivery import (
    Mail,
    answer_challenge,
    confirm_address,
    decrypt,
    evidence_ids,
    public_key,
    receive,
)


def new_key():
    return ECC.generate(curve="Curve25519")


def addition(origin, phone, payload):
    address = public_key(phone.delivery_key)
    confirm_address(
        origin, phone.key, address, partial(answer_challenge, phone, phone.delivery_key)
    )
    payload = dict(payload, encryption_key=address)
    return dict(
        payload,
        binding=encoding.sign(phone.seed, encoding.delivery_binding(origin, payload)),
    )


class PlainStory(Scenario):
    """Use the same public enrollment requests in the unencrypted control."""

    def _publish(self, name, device, payload):
        if payload["op"] == "add_device":
            payload = addition(self.origin, self.phones[payload["label"]], payload)
        super()._publish(name, device, payload)


class EncryptedStory(PlainStory):
    def __init__(self, directory):
        founders = {"a": "alice", "b": "bob", "c": "carol"}
        keys = {label: new_key() for label in founders}
        genesis = encoding.canonical(
            {
                "format": encoding.FORMAT,
                "kind": "genesis",
                "nonce": "00" * 32,
                "time": scenario.GENESIS_TIME,
                "policy": encoding.DELIVERY_POLICY,
                "members": [
                    {"member_id": name, "name": name.title()}
                    for name in founders.values()
                ],
                "devices": [
                    {
                        "device_key": KEY[label],
                        "member_id": name,
                        "label": label,
                        "encryption_key": public_key(keys[label]),
                    }
                    for label, name in founders.items()
                ],
            }
        )
        super().__init__(directory, genesis=genesis)
        for label, founder in self.devices.items():
            founder.delivery_key = keys[label]
        self.phones = {
            label: Device.create(directory / f"{label}.db", SEEDS[label], self.genesis)
            for label in ("c2", "b2", "c3")
        }
        for phone in self.phones.values():
            phone.delivery_key = new_key()
        self.mail = Mail()

    def _publish(self, name, device, payload):
        super()._publish(name, device, payload)
        notice = None
        if name == "X":
            notice = (self.b.key, {self.origin, self.id("P"), self.id("X")})
        self.mail.publish(device, notice=notice)

    def step5_alice_reconciles(self):
        super().step5_alice_reconciles()
        approved = {self.id(name) for name in ("G", "P", "X", "Y", "R")}
        self.mail.publish(self.a, notice=(self.b.key, approved))

    def _send(self, name, source, *targets):
        for target in targets:
            self.mail.deliver(source, self.id(name), target)


@pytest.fixture
def story(tmp_path):
    s = EncryptedStory(tmp_path)
    yield s
    for d in [*s.devices.values(), *s.phones.values()]:
        d.close()


def readable_tips(s, reader, forbidden="c3"):
    # Try every packet, even those routed to other devices. Count plaintext
    # access before any application-level check of recipient or authority.
    tips = []
    for packet in s.mail.archive.values():
        try:
            data = decrypt(reader.delivery_key, packet)
        except ValueError:
            continue
        bundle = data[96:]
        result = verify.verify(bundle, s.origin)
        assert result["status"] == "valid"
        tips.append(s.names[result["tip"]])
        assert s.id(forbidden) not in evidence_ids(bundle)
    return sorted(tips)


def test_same_views_and_receipts_as_plaintext(story, tmp_path, monkeypatch):
    # Equal clocks give the two runs identical signed objects for exact comparison.
    monkeypatch.setattr(
        device, "time", SimpleNamespace(time=lambda: scenario.GENESIS_TIME + 1)
    )
    plain_dir = tmp_path / "control"
    plain_dir.mkdir()
    plain = PlainStory(plain_dir, genesis=story.genesis)
    plain.phones = story.phones
    s = story
    for step in (
        "step1_carol_adds_phone",
        "step2_alice_removes_bob_and_bob_adds_device",
        "step3a_carol_gets_bobs_device",
        "step3b_everyone_sees_both",
        "step4_carol_tries_tablet",
        "step5_alice_reconciles",
        "step6a_bob_and_carol_get_r",
        "step6b_carol_accepts_bob_refuses",
        "step7_carol_adds_tablet",
        "step8_carol_exports",
    ):
        for run in (plain, s):
            if step == "step4_carol_tries_tablet":
                with pytest.raises(Refused, match="paused: conflict"):
                    run.step4_carol_tries_tablet()
            else:
                getattr(run, step)()
        for label, control in plain.devices.items():
            actual = s.devices[label]
            assert actual.view() == control.view(), (step, label)
            assert actual.receipts() == control.receipts(), (step, label)
    assert s.bundle_path.read_bytes() == plain.bundle_path.read_bytes()
    for d in plain.devices.values():
        d.close()

    # Both new Carol devices can start from the final sealed copy alone.
    for label in ("c2", "c3"):
        reader = s.phones[label]
        s.mail.deliver(s.c, s.id("c3"), reader)
        assert reader.followed() == s.id("c3")
        assert reader.export_bundle() == s.bundle_path.read_bytes()
    s.mail.deliver(s.b, s.id("Y"), s.phones["b2"])
    assert s.phones["b2"].followed() == s.id("Y")
    assert readable_tips(s, s.b) == ["P", "R", "X"]
    assert readable_tips(s, s.phones["b2"]) == ["Y"]
    # A replay cannot undo the owner's refusal or move a survivor back.
    s.mail.deliver(s.a, s.id("R"), s.b)
    assert s.b.view()["classification"] == "conflict"
    s.mail.deliver(s.a, s.id("X"), s.c)
    assert s.c.followed() == s.id("c3")


@pytest.mark.parametrize("saw_y", [False, True])
def test_carol_returns_to_a_reconciliation(story, saw_y):
    s = story
    s.step1_carol_adds_phone()
    s.step2_alice_removes_bob_and_bob_adds_device()
    if saw_y:
        s.step3a_carol_gets_bobs_device()
    s._send("Y", s.b, s.a)
    s._send("X", s.a, s.b)
    with pytest.raises(Refused, match="split"):
        s.mail.publish(s.a)
    s.step5_alice_reconciles()
    private = s.c.delivery_key
    s.c.close()
    s.c = Device(s.directory / "c.db")
    s.c.delivery_key = private
    s.devices["c"] = s.c
    s._send("R", s.a, s.c)
    if saw_y:
        assert s.c.view()["classification"] == "owner must choose"
        s.c.accept(s.id("R"))
    assert s.c.followed() == s.id("R")
    s._send("Y", s.b, s.c)
    assert s.c.followed() == s.id("R")
    s.step7_carol_adds_tablet()
    assert readable_tips(s, s.b) == ["P", "R", "X"]
    assert readable_tips(s, s.phones["b2"]) == ["Y"]


def test_independent_joins_and_new_readers(story):
    s = story
    s._publish("P", s.c, scenario._add("carol", "c2"))
    s._publish("Y", s.b, scenario._add("bob", "b2"))
    s._send("P", s.c, s.b)
    s._send("Y", s.b, s.c)
    assert s.b.publish_join() == s.c.publish_join()
    tip = s.mail.publish(s.b)
    assert s.mail.publish(s.c) == tip
    for reader in s.a, s.phones["b2"], s.phones["c2"]:
        assert (
            s.mail.archive[s.b.key, tip, reader.key]
            != s.mail.archive[s.c.key, tip, reader.key]
        )
        first, second = (s.c, s.b) if reader is s.phones["c2"] else (s.b, s.c)
        s.mail.deliver(first, tip, reader)
        assert reader.followed() == tip
        assert s.mail.deliver(second, tip, reader)["disposition"] == "duplicate"
        assert reader.export_bundle() == s.b.export_bundle()


def test_late_reconciliation_needs_a_new_disclosure_decision(story):
    s = story
    s.step1_carol_adds_phone()
    s.step2_alice_removes_bob_and_bob_adds_device()
    # Alice adds a device after removing Bob, before learning of his branch.
    alice_phone = Device.create(s.directory / "a2.db", bytes([7]) * 32, s.genesis)
    alice_phone.delivery_key = new_key()
    s.phones["a2"] = alice_phone
    s._publish(
        "Z",
        s.a,
        {
            "op": "add_device",
            "member_id": "alice",
            "device_key": alice_phone.key,
            "label": "a2",
        },
    )
    s._send("Y", s.b, s.a)
    x, y, z = s.id("X"), s.id("Y"), s.id("Z")
    late = s.a.publish_reconciliation([z, y], [x, z], [y])
    tip = encoding.decode_object(late)["id"]
    approved = {s.origin, s.id("P"), x, y, tip}
    with pytest.raises(Refused, match=z):
        s.mail.publish(s.a, notice=(s.b.key, approved))
    s.mail.publish(s.a)
    s.mail.deliver(s.a, tip, s.c)
    assert s.c.followed() == tip
    assert z in evidence_ids(s.c.export_bundle())
    assert readable_tips(s, s.b, "Z") == ["P", "X"]
    assert readable_tips(s, s.phones["b2"], "Z") == ["Y"]


def test_alice_redelivers_with_only_her_local_spine(story):
    s = story
    s.step1_carol_adds_phone()
    phone = s.phones["c2"]
    s.c.close()
    s.a.close()
    alice = Device(s.directory / "a.db")
    # No cached address, private encryption key, or old packet is available.
    fresh = Mail()
    tip = fresh.publish(alice)
    assert tip == s.id("P")
    fresh.deliver(alice, tip, phone)
    assert phone.followed() == tip
    assert phone.export_bundle() == alice.export_bundle()
    alice.close()


def test_unconfirmed_or_substituted_address(story):
    s = story
    phone = s.phones["c2"]
    with pytest.raises(ValueError):
        confirm_address(
            s.origin,
            phone.key,
            public_key(new_key()),
            partial(answer_challenge, phone, phone.delivery_key),
        )
    request = addition(s.origin, phone, scenario._add("carol", "c2"))
    with pytest.raises(encoding.EncodingError, match="binding"):
        s.c.publish(dict(request, encryption_key=public_key(new_key())))
    with pytest.raises(Refused, match="address"):
        s.c.publish(scenario._add("carol", "c2"))
    assert not s.c.published()


def test_genesis_selects_the_address_policy(story, tmp_path):
    genesis = encoding.decode_canonical(story.genesis)
    del genesis["devices"][0]["encryption_key"]
    with pytest.raises(encoding.EncodingError, match="missing keys"):
        encoding.decode_genesis(encoding.canonical(genesis))

    (tmp_path / "plain").mkdir()
    plain = Scenario(tmp_path / "plain")
    try:
        request = addition(
            story.origin, story.phones["c2"], scenario._add("carol", "c2")
        )
        with pytest.raises(encoding.EncodingError, match="binding"):
            plain.c.publish(request)
        request["binding"] = encoding.sign(
            SEEDS["c2"], encoding.delivery_binding(plain.origin, request)
        )
        with pytest.raises(Refused, match="address"):
            plain.c.publish(request)
    finally:
        for d in plain.devices.values():
            d.close()


def test_damaged_copy_and_wrong_courier_do_not_change_the_reader(story):
    s = story
    s.step1_carol_adds_phone()
    packet = s.mail.archive[s.c.key, s.id("P"), s.a.key]
    before = s.a.receipts()
    with pytest.raises(ValueError):
        receive(s.a, s.a.delivery_key, s.c.key, packet[:-1] + bytes([packet[-1] ^ 1]))
    with pytest.raises(ValueError, match="courier"):
        receive(s.a, s.a.delivery_key, s.b.key, packet)
    assert s.a.receipts() == before


def change_key(phone, replacement):
    new_address = public_key(replacement)
    confirm_address(
        phone.origin,
        phone.key,
        new_address,
        partial(answer_challenge, phone, replacement),
    )
    phone.publish(
        {
            "op": "replace_encryption_key",
            "previous": public_key(phone.delivery_key),
            "encryption_key": new_address,
        }
    )
    phone.delivery_key = replacement


def test_delayed_addition_cannot_undo_replacement(story):
    s = story
    # Alice misses the addition. The phone's first message to her includes
    # both the authorizing addition and the phone's own later replacement.
    s._publish("P", s.c, scenario._add("carol", "c2"))
    phone = s.phones["c2"]
    s._send("P", s.c, phone)
    old = phone.delivery_key
    change_key(phone, new_key())
    replacement = s.mail.publish(phone)
    s.mail.deliver(phone, replacement, s.a)
    s._send("P", s.c, s.a)
    assert s.a.followed() == replacement
    assert s.a.view()["acting_state"]["devices"][phone.key][
        "encryption_key"
    ] == public_key(phone.delivery_key)

    # Send genuinely new evidence. The old key opens P but no copy of X.
    # The original notice approval did not include the extra replacement.
    with pytest.raises(Refused, match=replacement):
        s._publish("X", s.a, {"op": "remove_member", "member_id": "bob"})
    s.mail.publish(s.a)
    s._send("X", s.a, phone)
    assert phone.followed() == s.id("X")
    assert decrypt(old, s.mail.archive[s.c.key, s.id("P"), phone.key])
    for (_, tip, _), packet in s.mail.archive.items():
        if tip == s.id("X"):
            with pytest.raises(ValueError):
                decrypt(old, packet)


def test_competing_replacements_pause_delivery(story):
    s = story
    s.step1_carol_adds_phone()
    phone = s.phones["c2"]
    s._send("P", s.c, phone)
    # Two copies of the same signing identity start at the same parent.
    restored = Device.create(s.directory / "restored.db", phone.seed, s.genesis)
    restored.delivery_key = phone.delivery_key
    s._send("P", s.c, restored)
    updates = []
    for sender in (phone, restored):
        change_key(sender, new_key())
        updates.append((sender, s.mail.publish(sender)))
    for reader, order in ((s.a, updates), (s.b, reversed(updates))):
        for sender, tip in order:
            s.mail.deliver(sender, tip, reader)
        assert reader.view()["classification"] == "conflict"
        with pytest.raises(Refused, match="split"):
            s.mail.publish(reader)
    restored.close()


def test_sender_still_uses_old_key_until_it_learns_of_replacement(story):
    s = story
    s.step1_carol_adds_phone()
    phone = s.phones["c2"]
    s._send("P", s.c, phone)
    old = phone.delivery_key
    change_key(phone, new_key())
    replacement = s.mail.publish(phone)

    # Bob has P. His device addition is concurrent with the phone's key change.
    s._publish("Y", s.b, scenario._add("bob", "b2"))
    packet = s.mail.archive[s.b.key, s.id("Y"), phone.key]
    with pytest.raises(ValueError):
        decrypt(phone.delivery_key, packet)
    assert verify.verify(decrypt(old, packet)[96:], s.origin)["tip"] == s.id("Y")

    # Bob learns of the replacement. A full join delivers Y under the new key.
    s.mail.deliver(phone, replacement, s.b)
    s.b.publish_join()
    join = s.mail.publish(s.b)
    s.mail.deliver(s.b, join, phone)
    assert phone.followed() == join
    assert phone.export_bundle() == s.b.export_bundle()
    with pytest.raises(ValueError):
        decrypt(old, s.mail.archive[s.b.key, join, phone.key])


@pytest.mark.parametrize(
    "keep_tablet", [False, True], ids=["reject-tablet", "keep-tablet"]
)
def test_retirement_races_with_phone_adding_tablet(story, keep_tablet):
    s = story
    phone, tablet = s.phones["c2"], s.phones["c3"]
    s.step1_carol_adds_phone()
    s._send("P", s.c, phone)

    # Both devices act on P. The laptop can't stop the phone sharing its own copy.
    s._publish("T", s.c, {"op": "retire_device", "device_key": phone.key})
    s._publish("Y", phone, scenario._add("carol", "c3"))
    retirement, addition = s.id("T"), s.id("Y")
    s._send("Y", phone, tablet)
    assert tablet.followed() == addition
    with pytest.raises(Refused, match="retired device"):
        s.mail.publish(s.c, notice=(phone.key, evidence_ids(s.c.export_bundle())))

    # Alice follows retirement first. Bob queues copies while he knows only Y.
    s._send("T", s.c, s.a)
    s._send("Y", phone, s.b)
    queued = s.mail.prepare(s.b)
    assert phone.key in queued[2] and tablet.key in queued[2]
    s._send("Y", phone, s.a, s.c)
    s._send("T", s.c, s.b)
    for reader in s.a, s.b, s.c:
        view = reader.view()
        assert view["classification"] == "conflict"
        assert set(view["heads"]) == {retirement, addition}
        with pytest.raises(Refused, match="split"):
            s.mail.publish(reader)
    with pytest.raises(Refused, match="reconsider"):
        s.mail.release(s.b, queued)

    # Keeping both changes requires replaying the addition before retirement.
    adopted = [addition, retirement] if keep_tablet else [retirement]
    rejected = [] if keep_tablet else [addition]
    s.c.publish_reconciliation([retirement, addition], adopted, rejected)
    decision = s.mail.publish(s.c)
    for reader in s.a, s.b:
        s.mail.deliver(s.c, decision, reader)
    assert s.a.followed() == decision
    if not keep_tablet:
        assert s.b.view()["classification"] == "owner must choose"
        with pytest.raises(Refused, match="reconsider"):
            s.mail.release(s.b, queued)
        s.b.accept(decision)
    assert s.b.followed() == decision
    with pytest.raises(Refused, match="reconsider"):
        s.mail.release(s.b, queued)
    assert (s.b.key, addition, phone.key) not in s.mail.archive
    assert (s.b.key, addition, tablet.key) not in s.mail.archive

    evidence = verify.verify(s.b.export_bundle(), s.origin)
    assert evidence["status"] == "valid"
    assert evidence["reconciliation"]["adopted"] == adopted
    assert evidence["reconciliation"]["rejected"] == rejected
    assert {b["event"] for b in evidence["branches"] if b["valid_at_parent"]} == {
        retirement,
        addition,
    }
    state = evidence["final_state"]
    assert state["devices"][s.c.key]["member_id"] == "carol"
    assert phone.key in state["retired_devices"] and phone.key not in state["devices"]
    assert (tablet.key in state["devices"]) == keep_tablet

    # Inspect actual decryptability, including evidence inside other packets.
    s._publish("N", s.b, scenario._add("bob", "b2"))
    s._send("N", s.b, s.c)
    assert s.c.followed() == s.id("N")
    for reader in phone, tablet:
        seen = set()
        for packet in s.mail.archive.values():
            try:
                raw = decrypt(reader.delivery_key, packet)
            except ValueError:
                continue
            seen.update(evidence_ids(raw[96:]))
        assert s.id("P") in seen
        eligible = reader is tablet and keep_tablet
        assert (decision in seen) == eligible
        assert (s.id("N") in seen) == eligible


def mutual_retirement(s, laptop_first):
    phone = s.phones["c2"]
    s.step1_carol_adds_phone()
    s._send("P", s.c, phone)
    s._publish("T", s.c, {"op": "retire_device", "device_key": phone.key})
    s._publish("L", phone, {"op": "retire_device", "device_key": s.c.key})
    assert (s.c.key, s.id("T"), phone.key) not in s.mail.archive
    assert (phone.key, s.id("L"), s.c.key) not in s.mail.archive

    first, second = (s.a, s.b) if laptop_first else (s.b, s.a)
    s._send("T", s.c, first)
    s._send("L", phone, second)
    s._send("L", phone, first)
    s._send("T", s.c, second)
    for peer in s.a, s.b:
        assert peer.view()["classification"] == "conflict"
        with pytest.raises(Refused, match="split"):
            s.mail.publish(peer)
    # Neither sibling has received the other decision.
    assert s.c.followed() == s.id("T")
    assert phone.followed() == s.id("L")
    assert s.c.get(s.id("L")) is None

    return phone


@pytest.mark.parametrize("laptop_first", [True, False])
def test_alice_reconciles_mutual_retirement_after_calling_carol(story, laptop_first):
    s = story
    phone = mutual_retirement(s, laptop_first)
    # Carol confirms the laptop to Alice out of band. Only Alice signs R.
    keep, reject = s.id("T"), s.id("L")
    s.a.publish_reconciliation([keep, reject], [keep], [reject])
    decision = s.mail.publish(s.a)
    s.names[decision] = "R"
    s.mail.deliver(s.a, decision, s.c)
    assert s.c.followed() == decision
    assert s.c.get(reject) == phone.get(reject)
    assert s.c.export_bundle() == s.a.export_bundle()

    # Bob's decision cannot hold up the laptop's next publication.
    s.mail.deliver(s.a, decision, s.b)
    if laptop_first:
        assert s.b.view()["classification"] == "owner must choose"
    else:
        assert s.b.followed() == decision
    s._publish("N", s.c, scenario._add("carol", "c3"))
    s._send("N", s.c, s.a, s.b)
    if laptop_first:
        assert s.b.view()["classification"] == "owner must choose"
        s.b.accept(decision)
        # Accept records R. Refreshing the view follows the child already on disk.
        assert s.b.followed() == decision
        assert s.b.view()["heads"] == [s.id("N")]
    for peer in s.a, s.b, s.c:
        assert peer.followed() == s.id("N")
        assert peer.export_bundle() == s.c.export_bundle()
    result = verify.verify(s.c.export_bundle(), s.origin)
    assert result["status"] == "valid"
    assert result["reconciliation"]["adopted"] == [keep]
    assert result["reconciliation"]["rejected"] == [reject]
    assert phone.key in result["final_state"]["retired_devices"]
    assert s.phones["c3"].key in result["final_state"]["devices"]
    assert phone.followed() == reject
    assert readable_tips(s, phone, "N") == ["P"]


def opposite_reconciliations(s, late):
    phone = mutual_retirement(s, laptop_first=True)
    retire_phone, retire_laptop = s.id("T"), s.id("L")
    tips = [retire_phone, retire_laptop]
    s.a.publish_reconciliation(tips, [retire_phone], [retire_laptop])
    s.b.publish_reconciliation(tips, [retire_laptop], [retire_phone])
    ra = s.mail.publish(s.a)
    rb = s.mail.publish(s.b)
    s.names[ra], s.names[rb] = "RA", "RB"
    s.mail.deliver(s.a, ra, s.c)
    s.mail.deliver(s.b, rb, phone)
    assert s.c.followed() == ra
    assert phone.followed() == rb

    s.mail.deliver(s.a, ra, s.b)
    if not late:
        s.mail.deliver(s.b, rb, s.a)
        assert s.a.view()["contested"] == [rb]
    assert s.b.view()["contested"] == [ra]

    return phone, ra, rb


@pytest.mark.parametrize("late", [False, True])
def test_opposite_reconciliations_after_bob_calls_carol(story, late):
    s = story
    phone, ra, rb = opposite_reconciliations(s, late)
    # Bob confirms the laptop with Carol. He cannot reject a reconciliation
    # inside another reconciliation, even with Alice's decision as the base.
    with pytest.raises(Refused, match="a copy is not an ordinary event"):
        s.b.publish_reconciliation([ra, rb], [], [rb], anchor=ra)
    s.b.accept(ra)
    assert s.b.view()["contested"] == [rb]
    with pytest.raises(Refused, match="split"):
        s.mail.publish(s.b)
    s.b.refuse(rb)
    assert s.b.view()["heads"] == [ra]

    s._publish("N", s.b, scenario._add("bob", "b2"))
    s._send("N", s.b, s.a, s.c)
    if late:
        assert s.a.followed() == s.id("N")
        s.mail.deliver(s.b, rb, s.a)
    assert s.a.view()["contested"] == [rb]
    with pytest.raises(Refused, match="split"):
        s.mail.publish(s.a)
    s.a.refuse(rb)
    s.mail.deliver(s.b, rb, s.a)
    for peer in s.a, s.b, s.c:
        assert peer.view()["heads"] == [s.id("N")]
        assert peer.followed() == s.id("N")
        assert peer.export_bundle() == s.c.export_bundle()
    assert s.a.get(rb) == s.b.get(rb) == phone.get(rb)
    assert rb not in evidence_ids(s.c.export_bundle())
    assert phone.followed() == rb
    assert readable_tips(s, phone, "N") == ["P", "RB"]


@pytest.mark.parametrize("late", [False, True])
def test_bob_withdraws_without_alice_intervening(story, late):
    s = story
    phone, ra, rb = opposite_reconciliations(s, late)
    s.b.publish_withdrawal(rb, ra)
    w = s.mail.publish(s.b)
    s.names[w] = "W"
    assert s.b.followed() == w
    assert s.a.followed() == s.c.followed() == ra
    assert s.a.view()["contested"] == ([] if late else [rb])

    s.mail.deliver(s.b, w, s.a)
    if late:
        s.mail.deliver(s.b, rb, s.a)
    assert s.a.view()["classification"] == "followed"
    assert s.a.followed() == w
    assert s.c.get(w) is None

    # The laptop and Bob's new device learn of the withdrawal through N alone.
    s._publish("N", s.b, scenario._add("bob", "b2"))
    new = s.phones["b2"]
    s._send("N", s.b, s.a, s.c, new)
    bundle = s.b.export_bundle()
    for peer in s.a, s.b, s.c, new:
        assert peer.followed() == s.id("N")
        assert peer.export_bundle() == bundle
        assert peer.get(rb) == phone.get(rb)
    result = verify.verify(bundle, s.origin)
    assert result["status"] == "valid"
    assert result["reconciliation"]["id"] == ra
    assert result["chain"][-2]["event"] == w
    description = result["chain"][-2]["description"]
    assert f"withdraws {rb[:8]} and follows {ra[:8]}" in description
    assert s.id("L")[:8] in description and s.id("T")[:8] in description
    assert phone.key in result["final_state"]["retired_devices"]
    assert s.c.key in result["final_state"]["devices"]
    assert phone.followed() == rb
    assert readable_tips(s, phone, "W") == ["P", "RB"]


def test_alice_cannot_withdraw_bobs_decision(story):
    s = story
    _, ra, rb = opposite_reconciliations(s, late=False)
    other = encoding.make_event(
        s.a.seed, s.origin, "withdrawal", ra, {"copies": [s.a.get(rb).hex()]}, 1
    )
    oid = encoding.decode_object(other)["id"]
    s.b.receive(other)
    assert s.b.view()["objects"][oid]["status"] == "invalid"
    assert s.b.view()["contested"] == [ra]
    assert verify.verify(s.b.export_bundle(oid), s.origin)["check"] == "authority"


def test_withdrawal_preserves_other_devices_choices_and_work(story):
    s = story
    phone, ra, rb = opposite_reconciliations(s, late=False)
    # An independent reader of the signed objects followed Bob first.
    reader = s.phones["c3"]
    reader.receive(s.c.get(s.id("P")))
    reader.receive(phone.get(rb))
    assert reader.followed() == rb
    withdrawal = s.b.publish_withdrawal(rb, ra)
    reader.receive(withdrawal)
    w = s.mail.publish(s.b)
    assert reader.view()["objects"][w]["status"] == "pending"
    reader.receive(s.a.get(ra))
    assert reader.view()["heads"] == [w]
    assert reader.view()["contested"] == [ra]
    assert reader.followed() == rb

    # The disconnected phone can still extend Bob's earlier decision.
    s._publish("X2", phone, scenario._add("carol", "c3"))
    s._send("X2", phone, s.b)
    assert s.b.view()["heads"] == sorted([w, s.id("X2")])
    assert s.b.view()["contested"] == [rb]
    with pytest.raises(Refused, match="split"):
        s.mail.publish(s.b)


def test_withdrawal_cannot_vouch_for_an_invalid_original(story):
    s = story
    _, ra, rb = opposite_reconciliations(s, late=False)
    body = encoding.decode_object(s.b.get(rb))["body"]
    # Omit the rejected retirement from Bob's original partition.
    invalid = encoding.make_event(
        s.b.seed,
        s.origin,
        "reconciliation",
        s.id("P"),
        dict(body["payload"], rejected=[]),
        1,
    )
    withdrawal = encoding.make_event(
        s.b.seed, s.origin, "withdrawal", ra, {"copies": [invalid.hex()]}, 2
    )
    oid = encoding.decode_object(withdrawal)["id"]
    s.a.receive(withdrawal)
    assert s.a.view()["objects"][oid]["status"] == "invalid"
    assert s.a.view()["contested"] == [rb]
    assert verify.verify(s.a.export_bundle(oid), s.origin)["check"] == "original"


@pytest.mark.parametrize("tablet_first", [True, False])
def test_bob_rejects_late_tablet_without_alice_intervening(story, tablet_first):
    s = story
    phone, ra, rb = opposite_reconciliations(s, late=False)
    tablet = s.phones["c3"]
    s.b.publish_withdrawal(rb, ra)
    w = s.mail.publish(s.b)
    s.names[w] = "W"
    if tablet_first:
        s.mail.deliver(s.b, w, s.a)
    s._publish("X2", phone, scenario._add("carol", "c3"))
    x = s.id("X2")
    s._send("X2", phone, tablet, s.b)
    assert s.b.view()["contested"] == [rb]
    if tablet_first:
        s._send("X2", phone, s.a)
        assert s.a.view()["contested"] == [rb]

    # Alice's decision alone does not account for Bob's competing decision.
    with pytest.raises(Refused, match="a copy is not an ordinary event"):
        s.b.publish_reconciliation([ra, x], [], [x], anchor=ra)
    # The phone cannot sponsor the tablet under the laptop's membership list.
    with pytest.raises(Refused, match="replay fails: signer is not a device"):
        s.b.publish_reconciliation([w, x], [x], [], anchor=w)
    s.b.publish_reconciliation([w, x], [], [x], anchor=w)
    decision = s.mail.publish(s.b)
    s.names[decision] = "R"
    for peer in s.a, s.c:
        s.mail.deliver(s.b, decision, peer)
    if not tablet_first:
        s._send("X2", phone, s.a)
    bundle = s.b.export_bundle()
    for peer in s.a, s.b, s.c:
        assert peer.view()["classification"] == "followed"
        assert peer.followed() == decision
        assert peer.export_bundle() == bundle
    result = verify.verify(bundle, s.origin)
    assert result["status"] == "valid"
    assert result["base"] == w
    assert result["reconciliation"]["rejected"] == [x]
    assert {ra, rb, w, x, decision} <= evidence_ids(bundle)
    assert (
        result["final_state"]
        == verify.verify(s.b.export_bundle(w), s.origin)["final_state"]
    )
    assert s.c.key in result["final_state"]["devices"]
    assert tablet.key not in result["final_state"]["devices"]
    assert phone.key in result["final_state"]["retired_devices"]

    s._publish("N", s.b, scenario._add("bob", "b2"))
    s._send("N", s.b, s.a, s.c)
    assert s.a.followed() == s.c.followed() == s.id("N")
    assert phone.followed() == tablet.followed() == x
    assert readable_tips(s, phone, "R") == ["P", "RB"]
    assert readable_tips(s, tablet, "R") == ["X2"]
