"""What every service function is handed: config, store, transports, clock."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from fortitude_api.config import ApiConfig
from fortitude_api.model_port import ApiModel
from fortitude_api.news_port import NewsPort, UnavailableNews
from fortitude_api.ratelimit import Clock, SlidingWindowLimiter
from fortitude_api.readiness import NoReadiness, ReadinessPort
from fortitude_api.rules_port import RulesPort, UnavailableRules
from fortitude_api.store import Store
from fortitude_api.trade_port import TradingPort, UnavailableTrading
from fortitude_api.transports import Mailer, PushSender, SmsSender
from fortitude_api.wallet import WalletPort

__all__ = ["Ctx", "ServiceError", "build_limiters"]


class ServiceError(Exception):
    """A refusal with a plain sentence. The router turns it into a response."""

    def __init__(
        self,
        status: int,
        message: str,
        *,
        code: str = "error",
        retry_after: int | None = None,
        extra: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.retry_after = retry_after
        self.extra = extra or {}


@dataclass(slots=True)
class Limiters:
    access_requests: SlidingWindowLimiter
    sends_ip: SlidingWindowLimiter
    sends_account: SlidingWindowLimiter
    verifies_ip: SlidingWindowLimiter
    # Failed-guess counter per identifier; the same for known and unknown ones.
    verify_failures: SlidingWindowLimiter
    # Wrong shared-passcode tries (R2): per address, and across everyone under
    # one key (an alert line, then a much higher ceiling).
    passcode_failures_ip: SlidingWindowLimiter
    passcode_failures: SlidingWindowLimiter
    exports: SlidingWindowLimiter
    research: SlidingWindowLimiter
    kisa: SlidingWindowLimiter
    kisa_intent: SlidingWindowLimiter


def build_limiters(config: ApiConfig, clock: Clock) -> Limiters:
    hour = 3600
    return Limiters(
        access_requests=SlidingWindowLimiter(config.access_requests_per_ip_hour, hour, clock),
        sends_ip=SlidingWindowLimiter(config.otp_max_sends_per_ip_hour, hour, clock),
        sends_account=SlidingWindowLimiter(config.otp_max_sends_per_hour, hour, clock),
        verifies_ip=SlidingWindowLimiter(config.otp_max_verifies_per_ip_hour, hour, clock),
        verify_failures=SlidingWindowLimiter(
            config.otp_max_attempts, config.otp_ttl_seconds, clock
        ),
        passcode_failures_ip=SlidingWindowLimiter(
            config.passcode_max_failures_per_ip_hour, hour, clock
        ),
        passcode_failures=SlidingWindowLimiter(config.passcode_max_failures_per_hour, hour, clock),
        # Assumption (spec 06): 10 downloads an hour.
        exports=SlidingWindowLimiter(10, hour, clock),
        # Assumption: ten research questions an hour, as spec 05 sets in the worker.
        research=SlidingWindowLimiter(10, hour, clock),
        # Assumption: thirty questions to Kisa an hour. The Rs 50 a day cap is separate.
        kisa=SlidingWindowLimiter(30, hour, clock),
        # Assumption: sixty chat messages an hour. Its own bucket, so a chat
        # message that turns out to be a question (and then asks Kisa) does not
        # spend two of his thirty questions.
        kisa_intent=SlidingWindowLimiter(60, hour, clock),
    )


@dataclass(slots=True)
class Ctx:
    config: ApiConfig
    store: Store
    mailer: Mailer
    sms: SmsSender
    push: PushSender
    wallet: WalletPort
    clock: Clock
    rules: RulesPort = field(default_factory=UnavailableRules)
    trading: TradingPort = field(default_factory=UnavailableTrading)
    news: NewsPort = field(default_factory=UnavailableNews)
    #: The model bridge (``model_port``). Empty: every model-backed route answers 503.
    model: ApiModel = field(default_factory=ApiModel)
    #: What ``/readyz`` checks (R4). Empty in tests: nothing to check.
    readiness: ReadinessPort = field(default_factory=NoReadiness)
    limiters: Limiters = field(init=False)

    def __post_init__(self) -> None:
        self.limiters = build_limiters(self.config, self.clock)

    def now(self) -> datetime:
        return self.clock()
