"""Runtime settings, read from environment variables."""

import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from . import federation

MODES = ("mock", "live")


@dataclass(frozen=True)
class Settings:
    mode: str  # "mock" (fixed scenario, no AI, no cost) or "live" (calls Claude)
    rate_per_minute: int = 10  # chat messages per client
    rate_per_day: int = 100
    max_cost_per_conversation: Decimal = Decimal("0.50")  # US dollars
    max_cost_per_day: Decimal = Decimal("5.00")
    # Proxies in front of the app that add the client address to X-Forwarded-For.
    # 0 locally (use the connection's address). On Cloud Run the default is 1 (Google's
    # front end); behind an extra load balancer it is 2.
    trusted_proxy_hops: int = 0


def _has_credentials() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def _has_cli_login() -> bool:
    """True if the Anthropic SDK finds a sign-in of its own, such as one made with
    `ant auth login`. Asks the SDK itself, so the answer matches what it will use.
    That reads only the non-secret profile settings, never the tokens."""
    import anthropic
    from anthropic.lib.credentials import default_credentials

    try:
        return default_credentials() is not None
    except anthropic.AnthropicError:  # e.g. a profile is named but its config is missing
        return False


def _number(name: str, default, kind, minimum):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = kind(raw)
        valid = value >= minimum and (kind is int or value.is_finite())
    except (ValueError, InvalidOperation):
        valid = False
    if not valid:
        raise ValueError(f"{name} must be a number of at least {minimum}, got {raw!r}")
    return value


def _limits() -> dict:
    d = Settings(mode="mock")
    # Cloud Run always sets K_SERVICE. There the connection comes from Google's front end,
    # so without a trusted hop every visitor would share one rate limit.
    default_hops = 1 if os.environ.get("K_SERVICE") else d.trusted_proxy_hops
    return {
        "rate_per_minute": _number("RATE_LIMIT_PER_MINUTE", d.rate_per_minute, int, 1),
        "rate_per_day": _number("RATE_LIMIT_PER_DAY", d.rate_per_day, int, 1),
        "max_cost_per_conversation": _number("MAX_COST_PER_CONVERSATION_USD", d.max_cost_per_conversation, Decimal, 0),
        "max_cost_per_day": _number("MAX_COST_PER_DAY_USD", d.max_cost_per_day, Decimal, 0),
        "trusted_proxy_hops": _number("TRUSTED_PROXY_HOPS", default_hops, int, 0),
    }


def load_settings() -> Settings:
    """APP_MODE=mock|live wins; without it, run live only when an API key or token is set.

    A typo in APP_MODE must never silently switch on the paid API, so unknown values
    and live mode without credentials stop the app at startup. A sign-in made with
    `ant auth login`, or the keyless sign-in on Cloud Run (federation.py), counts only
    when APP_MODE=live is set explicitly.
    """
    mode = os.environ.get("APP_MODE", "").strip().lower()
    if not mode:
        return Settings(mode="live" if _has_credentials() else "mock", **_limits())
    if mode not in MODES:
        raise ValueError(f"APP_MODE must be one of {MODES}, got {mode!r}")
    if mode == "live" and not (_has_credentials() or federation.configured() or _has_cli_login()):
        raise ValueError(
            "APP_MODE=live needs `ant auth login`, ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN"
            " or the Anthropic federation settings on Cloud Run"
        )
    return Settings(mode=mode, **_limits())
