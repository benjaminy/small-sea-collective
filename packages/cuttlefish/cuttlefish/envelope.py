"""How an encrypted object is laid out as bytes in storage.

    <format>\\n
    <JSON object holding the small fields, on one line>\\n
    <the encrypted bytes, as they are>

Encrypted contents can be large, so they are not turned into text.
Parsing checks only the layout. Whoever opens the object authenticates it.
"""

import json

INVITATION_SNAPSHOT_FORMAT = "small-sea/invitation-snapshot/1"


def pack(format: str, header: dict, ciphertext: bytes) -> bytes:
    # json.dumps escapes newlines, so the header is always a single line.
    return b"\n".join((format.encode(), json.dumps(header, sort_keys=True).encode(), ciphertext))


def unpack(format: str, payload: bytes) -> tuple[dict, bytes]:
    """Split an object into its header and encrypted bytes, or raise ValueError."""
    parts = payload.split(b"\n", 2)
    if parts[0] != format.encode():
        raise ValueError(f"Not a {format} envelope")
    if len(parts) != 3:
        raise ValueError("Envelope is cut short")
    header = json.loads(parts[1])
    if not isinstance(header, dict):
        raise ValueError("Envelope header is not a JSON object")
    return header, parts[2]
