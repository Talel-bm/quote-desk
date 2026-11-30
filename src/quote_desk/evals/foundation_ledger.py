"""Foundation scored per error kind against the generator's error ledger (evals only).

    uv run quote-desk eval-foundation        # seed 42; writes evals/results/foundation_ledger.json

The ledger (truth table, SPEC 1.6) lists every planted error: table, key, column, kind,
original and corrupted value. For each entry this module asks whether Foundation did the
right thing, by kind:
- legacy part number: the crosswalk maps it to the true product;
- job moved to a legacy part: the cleaned job points at the true product again;
- quote rows, cancelled partial costs: kept out of `cost_history` (quarantined);
- x10 typos: in the review queue;
- kg recorded as lb: the cleaned BOM quantity is the true kg (within 1%);
- repeated PO line: quarantined as a repeated key; unknown supplier: in review;
- blank value: still blank after cleaning (policy: missing values are left for Forge,
  never invented), among rows that survive cleaning.
Recall per kind = handled / planted. Step 5's pass rule (>= 0.9 per kind, or a written
reason) is checked there; here the numbers are measured and reported.
"""

import json

import pandas as pd

from quote_desk import config
from quote_desk.foundation import clean
from quote_desk.foundation.contracts.lakeshore_erp import CONTRACT
from quote_desk.generate import synth_erp

RESULT = config.ROOT / "evals" / "results" / "foundation_ledger.json"


def keyed(table: pd.DataFrame, name: str) -> pd.DataFrame:
    keys = table.apply(lambda r: synth_erp.row_key(name, r), axis=1)
    return table.set_index(keys)


def handled(e: pd.Series, result: clean.Result, truth_tables: dict) -> bool:
    """Did Foundation do the right thing with this one planted error?"""
    kind, table, key = e["kind"], e["table"], e["key"]
    q, r = result.quarantine, result.review_queue
    cw = result.crosswalk.set_index("key")["master_key"]
    if kind == "legacy_part_number":
        # Merged with its true product, whichever of the two the engine kept as master
        # (the more-used key wins by policy).
        return key in cw.index and cw[key] == cw.get(e["original"], e["original"])
    if kind == "job_moved_to_legacy_part":
        jobs = result.tables["jobs"].set_index("job_id")["part_number"]
        return key in jobs.index and jobs[key] == cw.get(e["original"], e["original"])
    if kind in ("quote_row_in_jobs", "cancelled_partial_cost"):
        history = set(result.datasets["cost_history"]["job_id"])
        return key not in history and ((q["table"] == "cost_history") & (q["key"] == key)).any()
    if kind == "x10_typo":
        return bool(((r["table"] == "cost_history") & (r["key"] == key)).any())
    if kind == "kg_recorded_as_lb":
        cleaned = keyed(result.tables["boms"], "boms")
        true = keyed(truth_tables["boms"], "boms")
        parent, line = key.split("|")
        true_key = key
        key = f"{cw.get(parent, parent)}|{line}"  # the BOM moved to its product's master key
        if key not in cleaned.index or pd.isna(cleaned.loc[key, "qty"]):
            return False  # (lines whose quantity was also blanked are scored apart)
        return abs(float(cleaned.loc[key, "qty"]) / float(true.loc[true_key, "qty"]) - 1) < 0.01
    if kind == "kg_as_lb_and_blank":
        return False  # nothing to recover; reported, never counted as a conversion miss
    if kind == "repeated_po_line":
        hit = (q["table"] == "purchase_orders") & (q["key"] == key)
        return bool((hit & q["reason"].str.contains("repeated")).any())
    if kind == "unknown_supplier":
        hit = (r["table"] == "purchase_orders") & (r["key"] == key)
        return bool((hit & (r["reason"] == "orphan reference")).any())
    if kind == "blank_value":
        cleaned = keyed(result.tables[table], table)
        if key not in cleaned.index:
            return True  # the row left for another reason: nothing was invented
        value = cleaned.loc[key, e["column"]]
        value = value.iloc[0] if isinstance(value, pd.Series) else value
        return bool(pd.isna(value))
    raise ValueError(f"no scoring rule for kind {kind!r}")


def unrecoverable(ledger: pd.DataFrame) -> pd.Series:
    """An lb line whose quantity was also blanked has no kg left to recover: two planted
    errors on one cell. Counted apart so the conversion rule is scored on what it can do."""
    blanked = set(
        ledger.loc[(ledger["kind"] == "blank_value") & (ledger["table"] == "boms"), "key"]
    )
    return (ledger["kind"] == "kg_recorded_as_lb") & ledger["key"].isin(blanked)


def score(ledger: pd.DataFrame, result: clean.Result, truth_tables: dict) -> dict:
    """Recall per kind: {kind: {"planted", "handled", "recall", "detected_by"}}."""
    both = unrecoverable(ledger)
    ledger = ledger.assign(kind=ledger["kind"].where(~both, "kg_as_lb_and_blank"))
    hits = ledger.apply(lambda e: handled(e, result, truth_tables), axis=1)
    out = {}
    for kind, group in ledger.groupby("kind"):
        n, k = len(group), int(hits[group.index].sum())
        out[str(kind)] = {"planted": n, "handled": k, "recall": k / n,
                          "detected_by": str(group["detected_by"].iloc[0])}  # fmt: skip
    return out


def evaluate(seed: int = config.SEED) -> dict:
    """Build the messy and clean worlds, clean the messy one, score it, write the JSON."""
    tables, truth = synth_erp.build_world(seed, messy=True)
    clean_tables, _ = synth_erp.build_world(seed, messy=False)
    result = clean.run(tables, CONTRACT)
    scores = score(truth["ledger"], result, clean_tables)
    report = {"seed": seed, "label": "Measured, dev world", "kinds": scores}
    RESULT.parent.mkdir(parents=True, exist_ok=True)
    RESULT.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    for kind, s in scores.items():
        print(f"{kind:26} {s['handled']:4d}/{s['planted']:<4d} recall {s['recall']:.3f}"
              f"  ({s['detected_by']})")  # fmt: skip
    return report
