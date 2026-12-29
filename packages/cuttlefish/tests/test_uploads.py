"""Micro tests for uploads that a computer encrypts with one lasting secret.

Many of these repeat attacks from Experiments/keys_for_kept_work/ATTACKS.md.
"""

import hashlib
import hmac

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cuttlefish import uploads
from cuttlefish.uploads import UploadRefused, check_signature, label_for, new_secret, seal

TEAM = b"team-id-16-bytes"
PLACE = b"Alice's plans"
WORK = b"We leave at dawn."


class Computer:
    def __init__(self):
        key = Ed25519PrivateKey.generate()
        self.private = key.private_bytes_raw()
        self.public = key.public_key().public_bytes_raw()
        self.secret = new_secret()

    def upload(self, plaintext=WORK, *, team_id=TEAM, context=PLACE, secret=None):
        return seal(secret or self.secret, self.private,
                    team_id=team_id, context=context, plaintext=plaintext)


@pytest.fixture
def phone():
    return Computer()


@pytest.fixture
def carol():
    return Computer()


def read(payload, secret, *, team_id=TEAM, context=PLACE):
    return check_signature(payload, team_id=team_id, context=context).open(secret)


def refusal(action, *args, **kwargs):
    with pytest.raises(UploadRefused) as caught:
        action(*args, **kwargs)
    return caught.value.reason


def parts(payload):
    return uploads._unpack(payload)


def repack(fields, ciphertext):
    return uploads._pack(fields["team"], fields["context"], fields["writer"], fields["key"],
                         fields["nonce"], fields["signature"], ciphertext)


def sign_again(computer, fields, ciphertext, purpose=uploads._SIGNATURE_PURPOSE):
    """Sign whatever the fields now say, as an attacker with `computer` would."""
    about = uploads._associated_data(
        fields["team"], fields["context"], fields["writer"], fields["key"])
    signed = uploads._length_prefixed(purpose, about, fields["nonce"], ciphertext)
    signature = Ed25519PrivateKey.from_private_bytes(computer.private).sign(signed)
    return repack({**fields, "signature": signature}, ciphertext)


# --- what should work ---


@pytest.mark.parametrize("plaintext", [b"", b"\n\n", bytes(range(256)) * 40])
def test_an_upload_opens_and_names_its_writer(phone, plaintext):
    upload = check_signature(phone.upload(plaintext), team_id=TEAM, context=PLACE)
    assert upload.writer_public_key == phone.public
    assert upload.key_label == label_for(phone.secret)
    assert upload.open(phone.secret) == plaintext


def test_one_secret_opens_every_upload_in_any_order_and_as_often_as_wanted(phone):
    made = [phone.upload(str(n).encode()) for n in range(20)]
    for _ in range(2):
        assert [read(p, phone.secret) for p in reversed(made)] == [
            str(n).encode() for n in reversed(range(20))]


def test_the_same_work_uploaded_twice_looks_different(phone):
    (one, first), (two, second) = parts(phone.upload()), parts(phone.upload())
    assert one["nonce"] != two["nonce"] and first != second


def test_a_new_secret_shuts_out_someone_who_holds_the_old_one(phone):
    before, old = phone.upload(b"before"), phone.secret
    phone.secret = new_secret()
    after = check_signature(phone.upload(b"after"), team_id=TEAM, context=PLACE)
    assert read(before, old) == b"before"
    assert after.key_label != label_for(old)
    assert refusal(after.open, old) == "wrong_key"


def test_the_key_and_label_are_derived_as_documented():
    """HKDF-SHA256 worked out by hand, so a changed derivation can't pass unnoticed."""
    secret = bytes(range(32))

    def expected(purpose):
        extracted = hmac.new(bytes(32), secret, hashlib.sha256).digest()
        return hmac.new(extracted, purpose + b"\x01", hashlib.sha256).digest()

    label = expected(b"small-sea/upload/1/key-label")
    key = expected(b"small-sea/upload/1/encryption-key")
    assert label_for(secret) == label != key

    fields, ciphertext = parts(seal(
        secret, b"\x05" * 32, team_id=TEAM, context=PLACE, plaintext=WORK))
    about = uploads._associated_data(TEAM, PLACE, fields["writer"], label)
    assert AESGCM(key).decrypt(fields["nonce"], ciphertext, about) == WORK


# --- by the storage provider ---


def test_changing_any_byte_is_refused(phone):
    payload = phone.upload()
    assert read(payload, phone.secret) == WORK
    for at in range(len(payload)):
        for flip in (0x01, 0x20, 0x80):  # 0x20 turns "a" into "A"
            changed = payload[:at] + bytes([payload[at] ^ flip]) + payload[at + 1:]
            assert refusal(read, changed, phone.secret)


def test_adding_or_removing_bytes_is_refused(phone):
    payload = phone.upload()
    for changed in (payload + b"\0", payload[:-1], b"", payload.replace(b'{"', b'{ "', 1),
                    payload.replace(b"{", b'{"extra": "", ', 1)):
        assert changed != payload
        assert refusal(read, changed, phone.secret)


@pytest.mark.parametrize("elsewhere", [
    {"context": b"Alice's race"}, {"team_id": b"other-team-16-by"},
])
def test_an_upload_moved_to_another_place_or_team_is_refused(phone, elsewhere):
    assert refusal(read, phone.upload(), phone.secret, **elsewhere) == "context_mismatch"


def test_moving_the_boundary_between_team_and_place_is_refused(phone):
    fields, ciphertext = parts(phone.upload())
    team, place = TEAM + PLACE[:1], PLACE[1:]  # the same bytes in the same order
    moved = repack({**fields, "team": team, "context": place}, ciphertext)
    assert refusal(read, moved, phone.secret, team_id=team, context=place) == "invalid_signature"


def test_changed_contents_are_refused_before_anything_is_decrypted(phone):
    fields, ciphertext = parts(phone.upload())
    changed = repack(fields, bytes([ciphertext[0] ^ 1]) + ciphertext[1:])
    assert refusal(check_signature, changed, team_id=TEAM, context=PLACE) == "invalid_signature"


@pytest.mark.parametrize("field", ["team", "context", "writer", "key", "nonce", "signature"])
def test_a_field_from_another_real_upload_is_refused(phone, carol, field):
    fields, ciphertext = parts(phone.upload())
    other, _ = parts(carol.upload(team_id=b"other-team-16-by", context=b"elsewhere"))
    changed = repack({**fields, field: other[field]}, ciphertext)
    assert refusal(check_signature, changed, team_id=TEAM, context=PLACE) == "invalid_signature"


# --- by a teammate, who holds every secret but signs only as herself ---


def test_a_teammate_cannot_sign_as_the_phone(phone, carol):
    fields, _ = parts(phone.upload())
    label = label_for(phone.secret)
    about = uploads._associated_data(TEAM, PLACE, phone.public, label)
    key = uploads._derive(phone.secret, uploads._KEY_PURPOSE, 32)
    false = AESGCM(key).encrypt(fields["nonce"], b"by Carol", about)
    assert refusal(read, sign_again(carol, fields, false), phone.secret) == "invalid_signature"


def test_using_the_phones_secret_still_names_the_teammate_as_writer(phone, carol):
    upload = check_signature(
        carol.upload(b"by Carol", secret=phone.secret), team_id=TEAM, context=PLACE)
    assert upload.open(phone.secret) == b"by Carol"
    assert upload.writer_public_key == carol.public


def test_a_teammate_cannot_put_her_name_on_the_phones_encrypted_work(phone, carol):
    fields, ciphertext = parts(phone.upload())
    stolen = sign_again(carol, {**fields, "writer": carol.public}, ciphertext)
    assert refusal(read, stolen, phone.secret) == "ciphertext_invalid"


def test_a_false_secret_never_takes_the_place_of_a_real_one(phone):
    """Carol sends Bob a list with made-up secrets in it. He labels each one himself."""
    held = {label_for(s): s for s in (new_secret(), phone.secret, new_secret())}
    upload = check_signature(phone.upload(), team_id=TEAM, context=PLACE)
    assert len(held) == 3
    assert upload.open(held[upload.key_label]) == WORK


def test_a_secret_filed_under_the_wrong_label_is_refused(phone):
    upload = check_signature(phone.upload(), team_id=TEAM, context=PLACE)
    assert refusal(upload.open, new_secret()) == "wrong_key"


def test_a_signature_made_for_another_purpose_is_refused(phone):
    fields, ciphertext = parts(phone.upload())
    assert read(sign_again(phone, fields, ciphertext), phone.secret) == WORK
    for purpose in (b"", b"small-sea/upload/2/signature"):
        assert refusal(read, sign_again(phone, fields, ciphertext, purpose),
                       phone.secret) == "invalid_signature"
