"""Demand classification and forecasting.

- Syntetos-Boylan demand patterns (ADI / CV^2): smooth, erratic, intermittent, lumpy.
- Forecasters: simple exponential smoothing (SES), Holt (additive trend), Croston, SBA
  (Syntetos-Boylan approximation) and TSB (Teunter-Syntetos-Babai).
- Method selection by pattern and holdout error (MASE).
- ABC (value), XYZ (variability) and VEN (criticality) classification -> target service levels.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

ADI_CUTOFF = 1.32
CV2_CUTOFF = 0.49


@dataclass(frozen=True)
class Forecast:
    method: str
    rate: float  # forecast demand per period (mean)
    fitted: np.ndarray  # one-step-ahead forecasts aligned with the series (fitted[t] forecasts y[t])
    sigma: float  # std of one-step errors (for safety stock)


# ---------------------------------------------------------------- classification

def demand_pattern(y: np.ndarray) -> tuple[str, float, float]:
    """Return (pattern, ADI, CV^2 of non-zero demand sizes)."""
    y = np.asarray(y, dtype=float)
    nz = y[y > 0]
    if len(nz) == 0:
        return "intermittent", float("inf"), 0.0
    adi = len(y) / len(nz)
    cv2 = float((nz.std() / nz.mean()) ** 2) if len(nz) > 1 else 0.0
    if adi < ADI_CUTOFF:
        return ("smooth" if cv2 < CV2_CUTOFF else "erratic"), adi, cv2
    return ("intermittent" if cv2 < CV2_CUTOFF else "lumpy"), adi, cv2


def abc_classes(annual_values: dict, a_share: float = 0.80, b_share: float = 0.95) -> dict:
    """ABC by cumulative share of annual consumption value."""
    items = sorted(annual_values.items(), key=lambda kv: kv[1], reverse=True)
    total = sum(v for _, v in items) or 1.0
    out, cum = {}, 0.0
    for k, v in items:
        cum += v
        share_before = (cum - v) / total
        out[k] = "A" if share_before < a_share else ("B" if share_before < b_share else "C")
    return out


def xyz_class(y: np.ndarray, x_cut: float = 0.5, y_cut: float = 1.0) -> str:
    """XYZ by coefficient of variation of period demand."""
    y = np.asarray(y, dtype=float)
    m = y.mean()
    cv = float(y.std() / m) if m > 0 else float("inf")
    return "X" if cv <= x_cut else ("Y" if cv <= y_cut else "Z")


def target_service_level(ven: str, abc: str) -> float:
    """Cycle service level target: criticality (VEN) first, value class second (WHO practice:
    never trade availability of vital medicines for inventory value)."""
    base = {"V": 0.99, "E": 0.95, "N": 0.90}[ven]
    adj = {"A": -0.01, "B": 0.0, "C": 0.01}[abc] if ven != "V" else 0.0
    return min(0.995, max(0.80, base + adj))


# ---------------------------------------------------------------- forecasters

def ses(y: np.ndarray, alpha: float = 0.2) -> Forecast:
    y = np.asarray(y, dtype=float)
    f = np.empty(len(y))
    level = y[: min(7, len(y))].mean()
    for t, v in enumerate(y):
        f[t] = level
        level = alpha * v + (1 - alpha) * level
    return Forecast("SES", float(level), f, _sigma(y, f))


def holt(y: np.ndarray, alpha: float = 0.2, beta: float = 0.05) -> Forecast:
    y = np.asarray(y, dtype=float)
    f = np.empty(len(y))
    level, trend = y[: min(7, len(y))].mean(), 0.0
    for t, v in enumerate(y):
        f[t] = max(0.0, level + trend)
        new_level = alpha * v + (1 - alpha) * (level + trend)
        trend = beta * (new_level - level) + (1 - beta) * trend
        level = new_level
    return Forecast("Holt", float(max(0.0, level + trend)), f, _sigma(y, f))


def croston(y: np.ndarray, alpha: float = 0.1, variant: str = "croston") -> Forecast:
    """Croston's method; variant 'sba' applies the Syntetos-Boylan bias correction (1 - alpha/2)."""
    y = np.asarray(y, dtype=float)
    f = np.empty(len(y))
    nz = np.flatnonzero(y > 0)
    if len(nz) == 0:
        return Forecast(variant.upper(), 0.0, np.zeros(len(y)), 0.0)
    z = y[nz[0]]  # demand size estimate
    p = float(nz[0] + 1)  # inter-demand interval estimate
    q = 1  # periods since last demand
    corr = (1 - alpha / 2) if variant == "sba" else 1.0
    for t, v in enumerate(y):
        f[t] = corr * z / p
        if v > 0:
            z = alpha * v + (1 - alpha) * z
            p = alpha * q + (1 - alpha) * p
            q = 1
        else:
            q += 1
    name = "SBA" if variant == "sba" else "Croston"
    return Forecast(name, float(corr * z / p), f, _sigma(y, f))


def tsb(y: np.ndarray, alpha: float = 0.1, beta: float = 0.05) -> Forecast:
    """Teunter-Syntetos-Babai: smooths demand probability every period (handles obsolescence)."""
    y = np.asarray(y, dtype=float)
    f = np.empty(len(y))
    nz = y[y > 0]
    prob = (y > 0).mean() if len(y) else 0.0
    size = nz.mean() if len(nz) else 0.0
    for t, v in enumerate(y):
        f[t] = prob * size
        occurred = 1.0 if v > 0 else 0.0
        prob = beta * occurred + (1 - beta) * prob
        if v > 0:
            size = alpha * v + (1 - alpha) * size
    return Forecast("TSB", float(prob * size), f, _sigma(y, f))


def _sigma(y: np.ndarray, f: np.ndarray, burn: int = 14) -> float:
    e = (y - f)[burn:] if len(y) > burn + 2 else (y - f)
    return float(np.std(e)) if len(e) else 0.0


# ---------------------------------------------------------------- accuracy & selection

def mase(y_true: np.ndarray, y_pred: np.ndarray, y_train: np.ndarray) -> float:
    """Mean absolute scaled error, scaled by the in-sample naive (lag-1) forecast MAE."""
    scale = np.mean(np.abs(np.diff(y_train))) if len(y_train) > 1 else 0.0
    mae = float(np.mean(np.abs(np.asarray(y_true) - np.asarray(y_pred))))
    return mae / scale if scale > 0 else mae


def candidates_for(pattern: str):
    if pattern in ("smooth", "erratic"):
        return [ses, holt, lambda y: croston(y, variant="sba")]
    return [lambda y: croston(y, variant="sba"), croston, tsb, ses]


def select_forecast(y: np.ndarray, holdout: int = 56) -> tuple[Forecast, dict]:
    """Pick the forecaster with the lowest holdout MASE among those suited to the pattern,
    then refit it on the full history."""
    y = np.asarray(y, dtype=float)
    pattern, adi, cv2 = demand_pattern(y)
    train, test = y[:-holdout], y[-holdout:]
    scores = {}
    best_fn, best_score = None, float("inf")
    for fn in candidates_for(pattern):
        fc = fn(train)
        score = mase(test, np.full(len(test), fc.rate), train)
        scores[fc.method] = score
        if score < best_score:
            best_fn, best_score = fn, score
    final = best_fn(y)
    return final, {"pattern": pattern, "adi": adi, "cv2": cv2, "holdout_mase": scores}
