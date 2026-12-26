"""Print a VAPID keypair for `.env`.

`make gen-vapid` has pointed at this file since F2 and it was never written, so
the target failed with "No such file or directory" and web push could not be
set up at all. Module 3 found it.

VAPID (RFC 8292) identifies our server to a browser's push service. The keypair
is a P-256 ECDSA key: the browser is given the public half when it subscribes,
and we sign each push with the private half. Neither is a user secret, but the
private key lets anyone send push to our subscribers, so it belongs in `.env`
and nowhere else - not in git, not in a log, not in the front-end bundle
(rule 12).

    make gen-vapid

Prints the two lines to paste into `.env`. It prints nothing else, so the
output can be appended straight to the file. Run it once: regenerating the key
invalidates every existing subscription, and every installed app has to
re-subscribe.

The encoding is what the Web Push API expects and what `pywebpush` reads:
base64url without padding, the private key as the raw 32-byte scalar and the
public key as the 65-byte uncompressed point (0x04 || X || Y).
"""

from __future__ import annotations

import base64

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


def _b64url(raw: bytes) -> str:
    """base64url, unpadded - the encoding RFC 8292 and the browser API use."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def generate() -> tuple[str, str]:
    """A fresh P-256 keypair as (private, public), both base64url."""
    key = ec.generate_private_key(ec.SECP256R1())

    # The raw scalar, fixed at 32 bytes. `to_bytes` pads a short value, which
    # matters: a key whose scalar happens to be small would otherwise encode
    # shorter than 32 bytes and be rejected by some push services.
    private_raw = key.private_numbers().private_value.to_bytes(32, "big")

    # 0x04 || X || Y. X9.62 uncompressed point, 65 bytes.
    public_raw = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)

    return _b64url(private_raw), _b64url(public_raw)


def main() -> None:
    private, public = generate()
    print(f"VAPID_PRIVATE_KEY={private}")
    print(f"VAPID_PUBLIC_KEY={public}")


if __name__ == "__main__":
    main()
