"""The cost model: a calibrated P10 / P50 / P90 range for any catalog configuration.

Design (ADR 6):
- target: log(actual / should-cost), what should-cost misses (quantity effects, options,
  customers, timing). Predicting a ratio lets metal price moves flow through
  should-cost, where they belong, so the model never extrapolates past seen prices;
- one global LightGBM per quantile (10%, 50%, 90%), product family as a feature;
- conformalized quantile regression (Romano et al. 2019): the raw P10/P90 are widened
  (or narrowed) by one amount learned on the most recent slice of the training data,
  so that about 80% of actual costs fall inside. Per family when it has enough rows.
Only facts known at the quote date are features (`FEATURES` with `known_at`).
"""

from dataclasses import dataclass, field
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd

QUANTILES = (0.1, 0.5, 0.9)
COVERAGE = 0.8
CAL_SHARE = 0.25  # the most recent quarter of the training rows calibrates the range
MIN_GROUP_CAL = 100  # a family needs this many calibration rows for its own adjustment

OPTION_NUMERIC = ["kva", "primary_v", "phase", "k_factor", "gauge", "amps", "circuits"]
NUMERIC = [*OPTION_NUMERIC, "quantity", "log_should_cost", "material_share", "metal_trend_3m"]
CATEGORICAL = ["product_family", "secondary_v", "winding", "enclosure", "efficiency", "size",
               "finish", "nema_rating", "voltage", "main_device", "bus_material", "mounting",
               "segment", "customer_id"]  # fmt: skip
# The shop's open backlog per work center on the quote date (forge/backlog.py): one
# column per work center the ERP lists, so no work-center id is written here.
BACKLOG_PREFIX = "backlog_"
# Every feature is known when the quote is written (leakage rule; tested).
KNOWN_AT = {name: "quote" for name in NUMERIC + CATEGORICAL} | {BACKLOG_PREFIX + "*": "quote"}
PARAMS: dict[str, Any] = {"n_estimators": 400, "learning_rate": 0.03, "num_leaves": 15,
          "min_child_samples": 20, "verbose": -1}  # fmt: skip


def metal_trend(prices: pd.DataFrame, metal: str, month: str) -> float:
    """Relative change of a metal's price over the 3 published months before `month`."""
    series = prices.loc[prices.index < month, metal]
    if len(series) < 4:
        return 0.0
    return float(series.iloc[-1] / series.iloc[-4] - 1)


def main_metal(df: pd.DataFrame) -> pd.Series:
    """The metal that moves a row's cost most: the winding (transformers), the bus
    (panelboards), else steel."""
    metal = df["winding"].astype("string").fillna(df.get("bus_material", pd.Series(
        pd.NA, index=df.index, dtype="string")).astype("string"))  # fmt: skip
    return metal.where(metal.isin(["copper", "aluminum"]), "electrical_steel")


def features(df: pd.DataFrame, prices: pd.DataFrame) -> pd.DataFrame:
    """Model inputs from rows that already carry should-cost columns."""
    X = pd.DataFrame(index=df.index)
    for col in [*OPTION_NUMERIC, "quantity"]:
        X[col] = pd.to_numeric(df.get(col), errors="coerce")
    X["log_should_cost"] = np.log(df["should_cost"])
    X["material_share"] = df["sc_material"] / df["should_cost"]
    metal = main_metal(df)
    X["metal_trend_3m"] = [
        metal_trend(prices, m, str(d)[:7]) for m, d in zip(metal, df["quote_date"], strict=True)
    ]
    backlog = sorted(c for c in df.columns if c.startswith(BACKLOG_PREFIX))
    for col in backlog:
        X[col] = pd.to_numeric(df[col], errors="coerce")
    for col in CATEGORICAL:
        values = df[col] if col in df.columns else pd.Series(pd.NA, index=df.index)
        X[col] = values.astype("string").fillna("none").astype("category")  # absent = none
    return X[NUMERIC + backlog + CATEGORICAL]


def align(X: pd.DataFrame, categories: dict[str, list[str]]) -> pd.DataFrame:
    """Use the training categories, so serving and training encode values the same way."""
    X = X.copy()
    for col, cats in categories.items():
        values = X[col].astype("string")
        values = values.where(values.isin(cats))  # a value never seen in training: unknown
        X[col] = pd.Categorical(values, categories=cats)
    return X


@dataclass
class CostModel:
    boosters: dict[float, lgb.Booster]
    categories: dict[str, list[str]]
    adjust: dict[str, float]  # conformal widening per family ("*" = all), in log units
    calibration_rows: dict[str, int] = field(default_factory=dict)

    def predict(self, X: pd.DataFrame) -> pd.DataFrame:
        """Calibrated log-ratio quantiles: columns lo, mid, hi."""
        X = align(X, self.categories)
        raw = np.column_stack([self.boosters[q].predict(X) for q in QUANTILES])
        raw.sort(axis=1)  # quantiles never cross
        widen = X["product_family"].astype("string").map(self.adjust).fillna(self.adjust["*"])
        return pd.DataFrame(
            {"lo": raw[:, 0] - widen, "mid": raw[:, 1], "hi": raw[:, 2] + widen}, index=X.index
        )

    def factors(self, X: pd.DataFrame, top: int = 4) -> list[list[tuple[str, float]]]:
        """Per row, the features that moved the P50 most, as multipliers on should-cost.

        LightGBM's built-in TreeSHAP (pred_contrib) splits a prediction into per-feature
        contributions on the log scale; exp() turns each into a factor such as x1.07.
        """
        contrib = self.boosters[0.5].predict(align(X, self.categories), pred_contrib=True)
        names = list(X.columns)
        out = []
        for row in contrib:
            parts = sorted(zip(names, row[:-1], strict=True), key=lambda p: -abs(p[1]))[:top]
            out.append([(n, round(float(np.exp(v)), 3)) for n, v in parts])
        return out


def fit_booster(X: pd.DataFrame, y: np.ndarray, alpha: float, seed: int) -> lgb.Booster:
    model = lgb.LGBMRegressor(objective="quantile", alpha=alpha, random_state=seed, **PARAMS)
    model.fit(X, y)
    return model.booster_


def conformal_adjust(lo: np.ndarray, hi: np.ndarray, y: np.ndarray) -> float:
    """How much to widen [lo, hi] so that ~80% of y fall inside (split conformal, CQR).

    Score = how far y falls outside the interval (negative inside). The adjustment is
    the ceil((n+1) * 0.8)-th smallest score, which gives at least 80% coverage on new
    data from the same distribution.
    """
    scores = np.maximum(lo - y, y - hi)
    n = len(scores)
    k = min(n, int(np.ceil((n + 1) * COVERAGE)))
    return float(np.sort(scores)[k - 1])


def train(df: pd.DataFrame, prices: pd.DataFrame, seed: int = 42) -> CostModel:
    """Fit on rows with should-cost and actual cost; the latest rows calibrate the range."""
    df = df.sort_values("quote_date")
    X = features(df, prices)
    y = np.log(df["actual_unit_cost"] / df["should_cost"]).to_numpy()
    n_cal = max(30, int(len(df) * CAL_SHARE))
    fit_X, fit_y, cal_X, cal_y = X.iloc[:-n_cal], y[:-n_cal], X.iloc[-n_cal:], y[-n_cal:]
    categories = {c: list(fit_X[c].cat.categories) for c in CATEGORICAL}
    fit_X = align(fit_X, categories)
    boosters = {q: fit_booster(fit_X, fit_y, q, seed) for q in QUANTILES}
    model = CostModel(boosters, categories, {"*": 0.0})
    raw = model.predict(cal_X)
    model.adjust = {"*": conformal_adjust(raw["lo"].to_numpy(), raw["hi"].to_numpy(), cal_y)}
    model.calibration_rows = {"*": len(cal_y)}
    family = cal_X["product_family"].astype("string").to_numpy()
    for fam in np.unique(family):
        rows = family == fam
        if rows.sum() >= MIN_GROUP_CAL:
            model.adjust[str(fam)] = conformal_adjust(
                raw["lo"].to_numpy()[rows], raw["hi"].to_numpy()[rows], cal_y[rows]
            )
            model.calibration_rows[str(fam)] = int(rows.sum())
    return model


def predict_costs(model: CostModel, df: pd.DataFrame, prices: pd.DataFrame) -> pd.DataFrame:
    """P10 / P50 / P90 unit cost in dollars: should-cost x exp(calibrated log ratio)."""
    q = model.predict(features(df, prices))
    base = df["should_cost"].to_numpy()
    return pd.DataFrame(
        {
            "p10": base * np.exp(q["lo"]),
            "p50": base * np.exp(q["mid"]),
            "p90": base * np.exp(q["hi"]),
        },
        index=df.index,
    )
