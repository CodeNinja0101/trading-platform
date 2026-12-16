"""Immutable append-only JSONL audit logger."""

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

IST_OFFSET = timedelta(hours=5, minutes=30)


class AuditLogger:
    """Append-only JSONL logger keyed by IST trading date."""

    def __init__(self, log_dir: str = "logs"):
        self.log_dir = log_dir

    def log(
        self,
        event_type: str,
        payload: Dict[str, Any],
        now_utc: Optional[datetime] = None,
    ) -> str:
        """Append one audit record and return the log file path."""
        if now_utc is None:
            now_utc = datetime.now(timezone.utc)
        elif now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=timezone.utc)

        ist = now_utc + IST_OFFSET
        filename = f"audit-{ist.date().isoformat()}.jsonl"
        filepath = os.path.join(self.log_dir, filename)
        os.makedirs(self.log_dir, exist_ok=True)

        entry = {
            "utc": now_utc.isoformat(),
            "ist": ist.isoformat(),
            "event": event_type,
            "payload": payload,
        }
        with open(filepath, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        return filepath
