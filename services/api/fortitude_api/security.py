"""Hashing, code generation and contact normalisation.

Nothing here logs. A one-time code, an invite secret and a session token are
secrets (rule 12): they are generated with ``secrets``, shown once to the one
person who should have them, and stored only as an HMAC under ``OTP_PEPPER``.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Final
from uuid import UUID

__all__ = [
    "Contact",
    "csrf_for",
    "hash_code",
    "hash_invite",
    "hash_session",
    "mask_contact",
    "new_invite_secret",
    "new_otp",
    "new_session_token",
    "normalise_contact",
    "normalise_email",
    "normalise_personal_code",
    "normalise_phone",
    "personal_code",
    "split_invite",
    "split_session_cookie",
    "verify_hash",
]

_EMAIL_RE: Final = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s.]{2,}$")
_PHONE_RE: Final = re.compile(r"^\+91[6-9]\d{9}$")


def _mac(pepper: bytes, *parts: str) -> bytes:
    message = "\x1f".join(parts).encode("utf-8")
    return hmac.new(pepper, message, hashlib.sha256).digest()


def new_otp(length: int = 6) -> str:
    """A uniformly random numeric code, zero-padded."""
    return "".join(str(secrets.randbelow(10)) for _ in range(length))


def new_invite_secret() -> str:
    """32 random bytes, url-safe."""
    return secrets.token_urlsafe(32)


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_code(pepper: bytes, user_id: UUID, channel: str, code: str) -> bytes:
    return _mac(pepper, "otp", str(user_id), channel, code)


def hash_invite(pepper: bytes, secret: str) -> bytes:
    return _mac(pepper, "invite", secret)


def hash_session(pepper: bytes, token: str) -> bytes:
    return _mac(pepper, "session", token)


def csrf_for(pepper: bytes, session_token: str) -> str:
    """The CSRF value for a session, derived so the server needs to store nothing."""
    return _mac(pepper, "csrf", session_token).hex()


# No 0/O, 1/I/L or U: he types this by hand from a message.
_CODE_ALPHABET: Final = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
# Assumption: 8 characters (about 39 bits) behind the wrong-try limits is enough for the beta.
_CODE_LENGTH: Final = 8


def personal_code(pepper: bytes, passcode_hash: bytes, user_id: UUID) -> str:
    """One trader's own activation code, ``ABCD-2345`` (ADR 0014).

    Derived, like the CSRF value, so there is nothing to store. It depends on
    the shared passcode's hash, so changing BETA_PASSCODE changes every code.
    """
    number = int.from_bytes(_mac(pepper, "personal-code", passcode_hash.hex(), str(user_id)))
    chars = []
    for _ in range(_CODE_LENGTH):
        number, index = divmod(number, len(_CODE_ALPHABET))
        chars.append(_CODE_ALPHABET[index])
    return "".join(chars[:4]) + "-" + "".join(chars[4:])


def normalise_personal_code(raw: str) -> str:
    """What he typed, without the spaces, dashes and case a person gets wrong."""
    bare = re.sub(r"[\s\-\u2010-\u2015]", "", raw).upper()
    return f"{bare[:4]}-{bare[4:]}"


def verify_hash(expected: bytes, actual: bytes) -> bool:
    return hmac.compare_digest(expected, actual)


def split_invite(raw: str) -> tuple[UUID, str] | None:
    """``<invite id>.<secret>`` from the link, or None if it is malformed."""
    head, sep, secret = raw.partition(".")
    if not sep or not secret or len(secret) > 128:
        return None
    try:
        return UUID(head), secret
    except ValueError:
        return None


def split_session_cookie(raw: str) -> tuple[UUID, str] | None:
    """The cookie is ``<user id>.<token>``; the user id only picks the RLS scope."""
    return split_invite(raw)


# ---------------------------------------------------------------------------
# Contacts
# ---------------------------------------------------------------------------


def normalise_email(raw: str) -> str | None:
    value = raw.strip().lower()
    return value if _EMAIL_RE.match(value) else None


def normalise_phone(raw: str) -> str | None:
    """Indian mobile numbers only, as E.164 (``+919812345678``)."""
    digits = re.sub(r"[\s\-()]", "", raw.strip())
    if digits.startswith("0091"):
        digits = "+" + digits[2:]
    elif re.fullmatch(r"91[6-9]\d{9}", digits):
        digits = "+" + digits
    elif re.fullmatch(r"[6-9]\d{9}", digits):
        digits = "+91" + digits
    return digits if _PHONE_RE.match(digits) else None


class Contact:
    """A normalised email or phone, whichever the visitor typed."""

    __slots__ = ("email", "phone")

    def __init__(self, email: str | None, phone: str | None) -> None:
        self.email = email
        self.phone = phone

    @property
    def key(self) -> str:
        return self.email or self.phone or ""


def normalise_contact(raw: str) -> Contact | None:
    if "@" in raw:
        email = normalise_email(raw)
        return Contact(email, None) if email else None
    phone = normalise_phone(raw)
    return Contact(None, phone) if phone else None


def mask_contact(value: str) -> str:
    """``a***@example.com`` or ``+91*****678`` - enough to recognise, not to use."""
    if "@" in value:
        local, _, domain = value.partition("@")
        return f"{local[:1]}***@{domain}"
    return f"{value[:3]}{'*' * max(len(value) - 6, 0)}{value[-3:]}"
