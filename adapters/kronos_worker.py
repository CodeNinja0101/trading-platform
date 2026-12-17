"""Subprocess worker run inside Kronos/.venv to generate probabilistic price cones."""

import json
import os
import sys

import numpy as np
import pandas as pd


def main() -> None:
    req = json.loads(sys.stdin.read())
    bars = req["bars"]
    horizon = int(req.get("horizon", 12))
    kronos_root = req["kronos_root"]

    sys.path.insert(0, kronos_root)
    from model import Kronos, KronosPredictor, KronosTokenizer

    df = pd.DataFrame(
        [
            {
                "timestamps": pd.to_datetime(int(b["t"]), unit="s", utc=True).tz_localize(None),
                "open": float(b["o"]),
                "high": float(b["h"]),
                "low": float(b["l"]),
                "close": float(b["c"]),
                "volume": float(b.get("v") or 0.0),
                "amount": float(b.get("v") or 0.0) * float(b["c"]),
            }
            for b in bars
        ]
    )

    tokenizer_id = os.environ.get("KRONOS_TOKENIZER", "NeoQuasar/Kronos-Tokenizer-base")
    model_id = os.environ.get("KRONOS_MODEL", "NeoQuasar/Kronos-small")
    tokenizer = KronosTokenizer.from_pretrained(tokenizer_id)
    model = Kronos.from_pretrained(model_id)
    predictor = KronosPredictor(model, tokenizer, max_context=512)

    x_df = df[["open", "high", "low", "close", "volume", "amount"]]
    x_ts = df["timestamps"]
    last_ts = x_ts.iloc[-1]
    y_ts = pd.Series([last_ts + pd.Timedelta(minutes=5 * (i + 1)) for i in range(horizon)])

    n_samples = int(os.environ.get("KRONOS_SAMPLES", "10"))
    pred_list = predictor.predict_batch(
        df_list=[x_df] * n_samples,
        x_timestamp_list=[x_ts] * n_samples,
        y_timestamp_list=[y_ts] * n_samples,
        pred_len=horizon,
        T=1.0,
        top_p=0.9,
        sample_count=1,
        verbose=False,
    )
    terminal_closes = np.array([float(p["close"].iloc[-1]) for p in pred_list], dtype=float)
    p10, p50, p90 = np.percentile(terminal_closes, [10, 50, 90])
    print(
        json.dumps(
            {
                "p10": round(float(p10), 2),
                "p50": round(float(p50), 2),
                "p90": round(float(p90), 2),
            }
        )
    )


if __name__ == "__main__":
    main()
