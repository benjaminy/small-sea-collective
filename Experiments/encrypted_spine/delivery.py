"""Research transport for the spine demo. All keys and mailboxes are disposable."""

from hashlib import sha256
from secrets import token_bytes

from Crypto.Protocol import HPKE
from Crypto.Protocol.DH import import_x25519_public_key
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from small_sea_manager.spine import encoding, verify
from small_sea_manager.spine.device import Refused

PURPOSE = b"small-sea/spine-delivery-experiment/1"
AEAD = HPKE.AEAD.AES256_GCM
MAX_PACKET = 1024 * 1024


def public_key(private):
    return private.public_key().export_key(format="raw").hex()


def challenge_info(origin, device_key, address):
    return encoding.canonical(
        {
            "purpose": "spine-link-check/1",
            "origin": origin,
            "device": device_key,
            "encryption_key": address,
        }
    )


def confirm_address(origin, device_key, address, respond):
    """Challenge a locally linked device before publishing its address."""
    nonce = token_bytes(32)
    info = challenge_info(origin, device_key, address)
    box = HPKE.new(
        receiver_key=import_x25519_public_key(bytes.fromhex(address)),
        aead_id=AEAD,
        info=info,
    )
    answer = respond(box.enc, box.seal(nonce))
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(device_key)).verify(
        answer, info + nonce
    )


def answer_challenge(device, private, enc, ciphertext):
    info = challenge_info(device.origin, device.key, public_key(private))
    nonce = HPKE.new(receiver_key=private, enc=enc, aead_id=AEAD, info=info).unseal(
        ciphertext
    )
    return Ed25519PrivateKey.from_private_bytes(device.seed).sign(info + nonce)


def statement(origin, sender, recipient, public, bundle):
    return encoding.canonical(
        {
            "purpose": PURPOSE.decode(),
            "origin": origin,
            "sender": sender,
            "recipient": recipient,
            "encryption_key": public.hex(),
            "tip": encoding.decode_canonical(bundle)["tip"],
            "sha256": sha256(bundle).hexdigest(),
        }
    )


def seal(source, recipient, address, bundle):
    public = bytes.fromhex(address)
    signer = Ed25519PrivateKey.from_private_bytes(source.seed)
    signature = signer.sign(
        statement(source.origin, source.key, recipient, public, bundle)
    )
    box = HPKE.new(
        receiver_key=import_x25519_public_key(public), aead_id=AEAD, info=PURPOSE
    )
    return box.enc + box.seal(bytes.fromhex(source.key) + signature + bundle)


def decrypt(private, packet):
    if len(packet) > MAX_PACKET:
        raise ValueError("over experiment size limit")
    box = HPKE.new(receiver_key=private, enc=packet[:32], aead_id=AEAD, info=PURPOSE)
    return box.unseal(packet[32:])


def receive(target, private, expected_sender, packet):
    plaintext = decrypt(private, packet)
    sender, signature, bundle = plaintext[:32], plaintext[32:96], plaintext[96:]
    if sender.hex() != expected_sender:
        raise ValueError("unexpected courier")
    public = private.public_key().export_key(format="raw")
    Ed25519PublicKey.from_public_bytes(sender).verify(
        signature, statement(target.origin, expected_sender, target.key, public, bundle)
    )
    result = verify.verify(bundle, target.origin)
    if result["status"] != "valid":
        raise ValueError(result["reason"])

    # A bundle is sorted by ID. Feed only the tip and its dependencies into the
    # ordinary receive path. Reconciliation copies stay inside their container.
    raw = [bytes.fromhex(h) for h in encoding.decode_canonical(bundle)["objects"]]
    by_id = {encoding.decode_object(data)["id"]: data for data in raw}
    known = {
        oid
        for oid, item in target.view()["objects"].items()
        if item["status"] == "valid"
    }
    known.add(target.origin)

    def deliver(oid):
        data = by_id[oid]
        body = encoding.decode_object(data)["body"]
        dependencies = list(body["parents"])
        if body["kind"] == "join":
            dependencies.extend(body["payload"]["tips"])
        for dependency in dependencies:
            if dependency not in known:
                deliver(dependency)
        receipt = target.receive(data)
        if receipt["disposition"] == "refused":
            raise Refused(receipt["reason"])
        known.add(oid)
        return receipt

    return deliver(result["tip"])


def evidence_ids(bundle):
    pending = encoding.decode_bundle(bundle)["objects"]
    ids = set()
    while pending:
        obj = pending.pop()
        ids.add(obj["id"])
        pending.extend(obj.get("copies", []))
    return ids


class Mail:
    """The harness chooses delivery order independently of when copies were sealed."""

    def __init__(self):
        self.archive = {}

    def publish(self, source, *, notice=None):
        return self.release(source, self.prepare(source, notice=notice))

    def prepare(self, source, *, notice=None):
        """Seal locally. A disconnected sender may wait before releasing the copies."""
        view = source.view()
        devices = view["acting_state"]["devices"]
        if view["classification"] != "followed" or source.key not in devices:
            raise Refused("no ordinary distribution during a split or after removal")
        (tip,) = view["heads"]
        bundle = source.export_bundle(tip)
        recipients = {
            key: row["encryption_key"]
            for key, row in devices.items()
            if key != source.key
        }
        if notice is not None:
            # The operator approves a specific former device and the evidence
            # it may see. Check embedded copies as well as standalone objects.
            former, approved = notice
            head = next(
                obj["body"]
                for obj in encoding.decode_bundle(bundle)["objects"]
                if obj["id"] == tip
            )
            base = source.export_bundle(head["parents"][0])
            before = verify.verify(base, source.origin)["final_state"]["devices"]
            if former not in before or former in devices:
                raise Refused("notice recipient was not removed by this decision")
            if former in view["acting_state"]["retired_devices"]:
                raise Refused("no departure notice to a retired device")
            extra = evidence_ids(bundle) - approved
            if extra:
                raise Refused(f"notice needs review: {sorted(extra)}")
            recipients[former] = before[former]["encryption_key"]
        return (
            source.key,
            tip,
            {
                recipient: seal(source, recipient, address, bundle)
                for recipient, address in recipients.items()
            },
        )

    def release(self, source, queued):
        """A changed or disputed view requires a fresh distribution decision."""
        sender, tip, packets = queued
        view = source.view()
        if (
            sender != source.key
            or view["classification"] != "followed"
            or view["heads"] != [tip]
        ):
            raise Refused("reconsider queued delivery")
        for recipient, packet in packets.items():
            self.archive[sender, tip, recipient] = packet
        return tip

    def deliver(self, source, tip, target):
        packet = self.archive[source.key, tip, target.key]
        return receive(target, target.delivery_key, source.key, packet)
