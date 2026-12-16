"""Optional subprocess bridge to Kronos for probabilistic price/volatility cones."""

import json
import os
import subprocess
from typing import Any, Dict, List


def predict_cone(
    bars: List[Dict[str, Any]],
    horizon: int = 12,
    kronos_python: str = "../Kronos/.venv/Scripts/python.exe",
) -> Dict[str, Any]:
    """Run Kronos on strictly closed bars; returns available=False if .venv is absent."""
    if not os.path.exists(kronos_python):
        return {"available": False, "reason": "Kronos .venv python not found"}
    if len(bars) < 20:
        return {"available": False, "reason": "Need at least 20 closed bars for Kronos"}

    kronos_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "Kronos"))
    worker_path = os.path.join(os.path.dirname(__file__), "kronos_worker.py")
    payload = json.dumps({"bars": bars, "horizon": horizon, "kronos_root": kronos_root})
    try:
        result = subprocess.run(
            [kronos_python, worker_path],
            input=payload,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0:
            return {"available": False, "reason": f"Kronos subprocess failed: {result.stderr.strip()}"}

        cone = json.loads(result.stdout)
        last_close = float(bars[-1]["c"])
        p10, p50, p90 = float(cone["p10"]), float(cone["p50"]), float(cone["p90"])
        if p50 > last_close * 1.001:
            direction = "bullish"
        elif p50 < last_close * 0.999:
            direction = "bearish"
        else:
            direction = "neutral"
        return {"available": True, "p10": p10, "p50": p50, "p90": p90, "direction": direction}
    except Exception as exc:
        return {"available": False, "reason": str(exc)}
