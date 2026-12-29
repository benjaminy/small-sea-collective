"""Show that two senders pick the same one-time prekey from one bundle."""
from cuttlefish.prekeys import build_prekey_bundle, generate_identity_key_pair, generate_one_time_prekeys, generate_signed_prekey
from cuttlefish.x3dh import x3dh_send


def test_two_distinct_senders_choose_the_same_one_time_prekey():
    recipient = generate_identity_key_pair()
    signed, _ = generate_signed_prekey(recipient.signing_private_key)
    prekeys = generate_one_time_prekeys(20)
    bundle = build_prekey_bundle(b'recipient', recipient, signed, [key for key, _ in prekeys])
    first = x3dh_send(generate_identity_key_pair(), bundle)
    second = x3dh_send(generate_identity_key_pair(), bundle)
    assert first.initial_message.used_one_time_prekey_id == second.initial_message.used_one_time_prekey_id
    assert first.shared_secret != second.shared_secret
