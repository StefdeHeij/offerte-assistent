"""Runtime settings, read from environment variables."""

import os
from dataclasses import dataclass

MODES = ("mock", "live")


@dataclass(frozen=True)
class Settings:
    mode: str  # "mock" (fixed scenario, no AI, no cost) or "live" (calls Claude)


def _has_credentials() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def load_settings() -> Settings:
    """APP_MODE=mock|live wins; without it, run live only when Anthropic credentials are present.

    A typo in APP_MODE must never silently switch on the paid API, so unknown values
    and live mode without credentials stop the app at startup.
    """
    mode = os.environ.get("APP_MODE", "").strip().lower()
    if not mode:
        return Settings(mode="live" if _has_credentials() else "mock")
    if mode not in MODES:
        raise ValueError(f"APP_MODE must be one of {MODES}, got {mode!r}")
    if mode == "live" and not _has_credentials():
        raise ValueError("APP_MODE=live needs ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN")
    return Settings(mode=mode)
