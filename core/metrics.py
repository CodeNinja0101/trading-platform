"""Institutional portfolio & statistical validation metrics (Sharpe, Sortino, Max DD, Profit Factor, DSR)."""

import math
import statistics
from typing import Any, Dict, List


def _norm_cdf(z: float) -> float:
    """Standard normal cumulative distribution function Phi(z)."""
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    """Inverse standard normal CDF via bisection (stdlib-only, accurate to 1e-8)."""
    if not (0.0 < p < 1.0):
        raise ValueError("p must be in (0, 1)")
    lo, hi = -8.0, 8.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if _norm_cdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def deflated_sharpe_ratio(returns: List[float], n_trials: int = 1, periods_per_year: float = 252.0) -> Dict[str, float]:
    """Compute Bailey & Lopez de Prado (2014) Deflated Sharpe Ratio (DSR) from trade/daily returns."""
    t = len(returns)
    if t < 5:
        return {"sharpe": 0.0, "sr_zero": 0.0, "dsr": 0.0, "passes_95": False}

    mu = statistics.mean(returns)
    sd = statistics.stdev(returns)
    if sd <= 1e-12:
        return {"sharpe": 0.0, "sr_zero": 0.0, "dsr": 0.0, "passes_95": False}

    sr_non_ann = mu / sd
    sr_ann = sr_non_ann * math.sqrt(periods_per_year)

    # Sample skewness (gamma_3) and excess+3 kurtosis (gamma_4)
    m3 = sum((r - mu) ** 3 for r in returns) / t
    m4 = sum((r - mu) ** 4 for r in returns) / t
    gamma3 = m3 / (sd ** 3)
    gamma4 = m4 / (sd ** 4)

    var_sr = max(1e-12, (1.0 - gamma3 * sr_non_ann + ((gamma4 - 1.0) / 4.0) * (sr_non_ann ** 2)) / (t - 1))
    sigma_sr = math.sqrt(var_sr)

    if n_trials <= 1:
        sr0 = 0.0
    else:
        euler_gamma = 0.5772156649
        z1 = _norm_ppf(1.0 - 1.0 / n_trials)
        z2 = _norm_ppf(1.0 - 1.0 / (n_trials * math.e))
        sr0 = sigma_sr * ((1.0 - euler_gamma) * z1 + euler_gamma * z2)

    dsr = _norm_cdf((sr_non_ann - sr0) / sigma_sr)
    return {
        "sharpe_ann": round(sr_ann, 3),
        "sr_non_ann": round(sr_non_ann, 4),
        "sr_zero": round(sr0, 4),
        "dsr": round(dsr, 4),
        "passes_95": bool(dsr >= 0.95),
    }


def evaluate_trades(trade_pnls: List[float], initial_capital: float = 50000.0, n_trials: int = 1) -> Dict[str, Any]:
    """Compute Win%, Profit Factor, Expectancy, Max Drawdown, Sortino, and DSR."""
    n = len(trade_pnls)
    if n == 0:
        return {"trades": 0, "win_rate_pct": 0.0, "profit_factor": 0.0, "expectancy_inr": 0.0, "max_drawdown_pct": 0.0, "dsr": 0.0}

    wins = [p for p in trade_pnls if p > 0]
    losses = [p for p in trade_pnls if p <= 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    profit_factor = round(gross_win / gross_loss, 3) if gross_loss > 0 else (99.99 if gross_win > 0 else 0.0)

    equity = initial_capital
    peak = initial_capital
    max_dd = 0.0
    rets: List[float] = []
    for p in trade_pnls:
        rets.append(p / max(equity, 1.0))
        equity += p
        if equity > peak:
            peak = equity
        dd = (peak - equity) / peak
        if dd > max_dd:
            max_dd = dd

    downside = [min(0.0, r) for r in rets]
    dd_dev = math.sqrt(sum(d * d for d in downside) / len(downside)) if downside else 0.0
    sortino = round((statistics.mean(rets) / dd_dev) * math.sqrt(252.0), 3) if dd_dev > 1e-12 else 0.0
    dsr_res = deflated_sharpe_ratio(rets, n_trials=n_trials, periods_per_year=252.0)

    return {
        "trades": n,
        "win_rate_pct": round(100.0 * len(wins) / n, 2),
        "total_net_pnl": round(sum(trade_pnls), 2),
        "expectancy_inr": round(sum(trade_pnls) / n, 2),
        "profit_factor": profit_factor,
        "max_drawdown_pct": round(max_dd * 100.0, 2),
        "sortino_ann": sortino,
        **dsr_res,
    }
