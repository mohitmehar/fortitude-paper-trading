"""Outbound transports: email, SMS and web push.

Each is a Protocol so CI fakes it and never touches the network. The real ones
never log the message body, because the body of a sign-in email is the code.
"""

from __future__ import annotations

import asyncio
import json
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Literal, Protocol

from fortitude_api.config import ApiConfig

__all__ = [
    "DeliveryError",
    "Mailer",
    "PushResult",
    "PushSender",
    "SmsSender",
    "SmtpMailer",
    "UnavailableSms",
    "WebPushSender",
]


class DeliveryError(RuntimeError):
    """A message could not be handed to its transport. Never carries the body."""


class Mailer(Protocol):
    async def send(self, *, to: str, subject: str, body: str) -> None: ...


class SmsSender(Protocol):
    async def send(self, *, to_e164: str, body: str) -> None: ...


@dataclass(frozen=True, slots=True)
class PushResult:
    ok: bool
    # "gone" means the browser told us the subscription no longer exists.
    outcome: Literal["sent", "gone", "failed"]


class PushSender(Protocol):
    async def send(
        self, *, endpoint: str, p256dh: str, auth: str, payload: dict[str, str]
    ) -> PushResult: ...


class SmtpMailer:
    """Plain SMTP through the standard library, off the event loop."""

    def __init__(self, config: ApiConfig) -> None:
        self._config = config

    def _send_blocking(self, message: EmailMessage) -> None:
        cfg = self._config
        with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=10) as smtp:
            if cfg.smtp_username:
                smtp.starttls()
                smtp.login(cfg.smtp_username, cfg.smtp_password)
            smtp.send_message(message)

    async def send(self, *, to: str, subject: str, body: str) -> None:
        message = EmailMessage()
        message["From"] = self._config.smtp_from
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)
        try:
            await asyncio.to_thread(self._send_blocking, message)
        except (OSError, smtplib.SMTPException) as error:
            # The class name only: the exception text can echo the recipient.
            raise DeliveryError(type(error).__name__) from None


class UnavailableSms:
    """No SMS provider is chosen yet (Assumption), so a mobile code is refused."""

    async def send(self, *, to_e164: str, body: str) -> None:
        raise DeliveryError("sms_unavailable")


class WebPushSender:
    """Web push with VAPID through ``pywebpush``."""

    def __init__(self, config: ApiConfig) -> None:
        self._config = config

    def _send_blocking(
        self, endpoint: str, p256dh: str, auth: str, payload: dict[str, str]
    ) -> PushResult:
        from pywebpush import WebPushException, webpush

        try:
            webpush(
                subscription_info={"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}},
                data=json.dumps(payload),
                vapid_private_key=self._config.vapid_private_key,
                vapid_claims={"sub": self._config.vapid_subject},
                ttl=60,
                timeout=10,
            )
        except WebPushException as error:
            response = getattr(error, "response", None)
            status = getattr(response, "status_code", None)
            if status in (404, 410):
                return PushResult(ok=False, outcome="gone")
            return PushResult(ok=False, outcome="failed")
        return PushResult(ok=True, outcome="sent")

    async def send(
        self, *, endpoint: str, p256dh: str, auth: str, payload: dict[str, str]
    ) -> PushResult:
        if not self._config.vapid_private_key:
            return PushResult(ok=False, outcome="failed")
        try:
            return await asyncio.to_thread(self._send_blocking, endpoint, p256dh, auth, payload)
        except (OSError, ValueError):
            return PushResult(ok=False, outcome="failed")
