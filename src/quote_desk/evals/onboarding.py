"""Onboarding the acquired Québec plant, scored against the answer key (evals only).

    uv run quote-desk onboard-quebec

Runs the ordinary Foundation path on the workbook, exactly as for any new source:
load (Excel reader, header found by itself) -> draft a contract from the data alone ->
clean with it. Then compares with `truth/quebec.json`, which Foundation never saw:
- did the drafted contract find the right key of every table and the right links?
- were the planted problems caught (repeated order, order for an unknown client)?
- how many clients are North customers (same email domain), and is that right?
Writes `onboarding.json` next to the workbook; the web app's Evidence page shows it.
"""

import json
import sqlite3
from pathlib import Path

from quote_desk import config
from quote_desk.foundation.cli import clean_command
from quote_desk.foundation.draft_contract import load_contract_file
from quote_desk.foundation.load import load_source
from quote_desk.foundation.read import table
from quote_desk.generate.quebec import generate


def score(folder: Path) -> dict:
    workbook = folder / "quebec_export.xlsx"
    truth = json.loads((folder / "truth" / "quebec.json").read_text(encoding="utf-8"))
    raw = load_source(workbook)
    clean_command(str(workbook), None, str(folder / "foundation"))
    contract = load_contract_file(folder / "foundation" / "contract_draft.py")

    keys = {t: contract.table(t).primary_key for t in truth["keys"]}
    links = {
        (t.name, fk.column, fk.ref_table, fk.ref_column)
        for t in contract.tables
        for fk in t.foreign_keys
    }
    true_links = {(t, c, ref, truth["keys"][ref][0]) for t, c, ref in truth["links"]}

    db = sqlite3.connect(folder / "foundation" / "foundation.sqlite")
    quarantined = {
        r[0]
        for r in db.execute(
            "SELECT key FROM quarantine WHERE \"table\" = 'commandes' AND reason LIKE '%repeated%'"
        )
    }
    review = {
        r[0]
        for r in db.execute(
            "SELECT key FROM review_queue WHERE \"table\" = 'commandes'"
            " AND reason = 'orphan reference' AND detail LIKE '%not in clients%'"
        )
    }
    blanks = truth["planted"]["blank_prices"]
    marks = ",".join("?" * len(blanks))
    still_blank = db.execute(
        f"SELECT COUNT(*) FROM commandes WHERE no_commande IN ({marks})"
        " AND prix_unitaire_cad IS NULL",
        blanks,
    ).fetchone()[0]  # measured in the cleaned table, not copied from the answer key (audit 4a)
    noticed = {
        r[0]
        for sql in (
            "SELECT key FROM review_queue WHERE \"table\" = 'commandes'",
            "SELECT key FROM quarantine WHERE \"table\" = 'commandes'",
            "SELECT key FROM audit WHERE \"table\" = 'commandes'",
        )
        for r in db.execute(sql)
    }  # anything Foundation did with the row: reviewed, quarantined or changed
    db.close()
    planted = truth["planted"]

    north = table("customers").set_index("email_domain")["customer_id"]
    clients = raw["clients"]
    found = {
        c: north[d]
        for c, d in zip(clients["no_client"], clients["courriel_domaine"], strict=True)
        if d in north.index
    }
    right = sum(truth["shared_clients"].get(c) == n for c, n in found.items())
    return {
        "source": "quebec_export.xlsx",
        "tables": {name: len(df) for name, df in raw.items()},
        "keys_right": sum(keys[t] == k for t, k in truth["keys"].items()),
        "keys_total": len(truth["keys"]),
        "links_right": len(links & true_links),
        "links_total": len(true_links),
        "links_extra": sorted(" ".join(x) for x in links - true_links),
        "repeated_order_quarantined": planted["repeated_order"] in quarantined,
        "orphan_order_in_review": planted["orphan_order"] in review,
        "blank_prices_left_for_forge": int(still_blank),
        "blank_prices_planted": len(blanks),
        # Step 4d kinds the drafted contract has no rule for yet (Step 5): measured as is.
        "usd_orders_noticed": sum(k in noticed for k in planted.get("usd_orders", [])),
        "usd_orders_planted": len(planted.get("usd_orders", [])),
        "late_entries_noticed": sum(k in noticed for k in planted.get("late_entries", [])),
        "late_entries_planted": len(planted.get("late_entries", [])),
        "shared_clients": {
            "found": len(found),
            "right": right,
            "true": len(truth["shared_clients"]),
        },
    }


def onboard(seed: int = config.SEED) -> dict:
    folder = generate(seed).parent
    result = score(folder)
    (folder / "onboarding.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return result
