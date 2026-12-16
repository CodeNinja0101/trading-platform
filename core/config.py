import json
import os
from datetime import datetime
from typing import Any, Dict


class ConfigError(Exception):
    """Raised when configuration is invalid or cannot be loaded."""


def _parse_time(time_str: str) -> datetime:
    """Parse HH:MM string into a datetime object for comparison."""
    try:
        hour, minute = map(int, time_str.split(":"))
        return datetime.strptime(f"{hour:02d}:{minute:02d}", "%H:%M")
    except Exception as exc:
        raise ConfigError(f"Invalid time format: {time_str}. Expected HH:MM.") from exc


def load_config(path: str = "config/small_step.json") -> Dict[str, Any]:
    """Load and validate configuration from a JSON file against Constitution rules."""
    if not os.path.exists(path):
        raise ConfigError(f"Config file not found: {path}")

    try:
        with open(path, "r", encoding="utf-8") as f:
            config = json.load(f)
    except json.JSONDecodeError as e:
        raise ConfigError(f"Invalid JSON in config file: {e}") from e

    paper = config.get("paper", True)
    enable_live = os.environ.get("ENABLE_LIVE_TRADING")
    if not paper and enable_live != "true":
        raise ConfigError(
            "Paper trading is False but ENABLE_LIVE_TRADING is not 'true'. "
            "Set ENABLE_LIVE_TRADING=true to override."
        )

    if config.get("budget", 0) <= 0:
        raise ConfigError("budget must be > 0")

    max_loss = config.get("max_loss_per_trade_inr", 0)
    max_daily_loss = config.get("max_daily_loss_inr", 0)
    if max_loss <= 0 or max_daily_loss <= 0:
        raise ConfigError("max_loss_per_trade_inr and max_daily_loss_inr must be > 0")
    if max_loss > max_daily_loss:
        raise ConfigError("max_loss_per_trade_inr cannot exceed max_daily_loss_inr")

    min_order = config.get("min_order_inr", 0)
    max_order = config.get("max_order_inr", 0)
    if min_order <= 0 or max_order <= 0:
        raise ConfigError("min_order_inr and max_order_inr must be > 0")
    if min_order > max_order:
        raise ConfigError("min_order_inr cannot exceed max_order_inr")

    if config.get("tick_size", 0) <= 0:
        raise ConfigError("tick_size must be > 0")

    if config.get("min_reward_risk_net", 0) < 1.0:
        raise ConfigError("min_reward_risk_net must be >= 1.0")

    time_map = {}
    for key in ("no_entries_before", "no_entries_after", "flat_by"):
        val = config.get(key)
        if not val or not isinstance(val, str):
            raise ConfigError(f"Missing or invalid time string: {key}")
        time_map[key] = _parse_time(val)

    if not (time_map["no_entries_before"] < time_map["no_entries_after"]):
        raise ConfigError("no_entries_before must be earlier than no_entries_after")
    if not (time_map["no_entries_after"] < time_map["flat_by"]):
        raise ConfigError("no_entries_after must be earlier than flat_by")

    flat_by_dt = time_map["flat_by"]
    if flat_by_dt.hour > 15 or (flat_by_dt.hour == 15 and flat_by_dt.minute > 20):
        raise ConfigError("flat_by must be <= 15:20")

    return config
