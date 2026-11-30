"""The acquired Québec plant's ERP export: a new source in a new format (Step 4 slice).

    uv run quote-desk generate-quebec

It builds switchboards and control panels, which North does not make (SPEC 1.1).
One Excel workbook, the way an acquired plant would send it: French column names,
prices in Canadian dollars, metric only, its own numbering, a title line above each
table's headers, and a little mess (blank prices, a repeated order, an order for an
unknown client). About a third of its clients are North customers under name variants
(same email domain). Nothing about the workbook is described to Foundation: it has to
work the structure out (profile, draft contract) like with any new source.

The answer key goes to `truth/quebec.json` next to the workbook; only evals read it.
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd
from faker import Faker

from quote_desk import config
from quote_desk.generate import commodity, families, synth_erp
from quote_desk.generate import cost_model as cm

CAD_PER_USD = 1.37  # synthetic, fixed (a real build would use FRED DEXCAUS)
N_CLIENTS, N_SHARED, N_ORDERS = 30, 10, 400
# The plant builds what North does not (SPEC 1.1): switchboards and control panels.
N_ARTICLES = {"switchboard": 30, "control_panel": 30}
ORDERS_START, ORDER_DAYS = pd.Timestamp("2025-05-01"), 540  # ~18 months since acquisition
QUANTITIES = {"switchboard": [1, 1, 1, 2], "control_panel": [1, 1, 2, 3, 4]}
FAMILLE = {"switchboard": "tableau de distribution", "control_panel": "panneau de commande"}
FR = {  # English option values -> how the Québec ERP writes them
    "copper": "cuivre", "aluminum": "aluminium",
    "main breaker": "disjoncteur principal", "main switch": "interrupteur principal",
    "main lugs": "cosses principales",
    "none": "aucun", "utility": "service public", "digital": "numérique",
    "micro": "micro", "compact": "compact", "modular": "modulaire",
    "7 in": "7 po", "15 in": "15 po",
}  # fmt: skip
TITLE = "Lakeshore Québec - extraction ERP du {date}"


def variant(name: str, rng: np.random.Generator) -> str:
    """The same company written the way another system would: case, suffix, punctuation."""
    options = [
        name.upper(),
        name.replace(",", ""),
        name.replace(" Inc", " inc."),
        name.replace(" LLC", " llc").replace(" Ltd", " ltée"),
        f"{name} (Québec)",
    ]
    return str(options[rng.integers(len(options))])


def article_row(no: str, cfg: dict) -> dict:
    """One Québec article: French family and option columns, blank where not relevant."""
    sb = cfg["product_family"] == "switchboard"
    fr = FR.get
    return {
        "no_article": no,
        "famille": FAMILLE[cfg["product_family"]],
        "description": families.module(cfg).description(cfg),
        "amperage_a": cfg["sb_amps"] if sb else None,
        "sections": cfg["sections"] if sb else None,
        "barres": fr(cfg["bus_material"]) if sb else None,
        "appareil_principal": fr(cfg["sb_main"]) if sb else None,
        "mesurage": fr(cfg["metering"]) if sb else None,
        "pouvoir_coupure_ka": cfg["kaic"] if sb else None,
        "points_es": None if sb else cfg["io_points"],
        "automate": None if sb else fr(cfg["plc_size"]),
        "demarreurs": None if sb else cfg["starters"],
        "variateurs": None if sb else cfg["drives"],
        "ihm": None if sb else ("aucune" if cfg["hmi"] == "none" else fr(cfg["hmi"])),
        "boitier": None if sb else cfg["panel_nema"],
    }


def make_articles(rng: np.random.Generator) -> tuple[list[dict], dict[str, dict]]:
    """Unique switchboard and control-panel configurations, numbered the Québec way."""
    articles: list[dict] = []
    configs: dict[str, dict] = {}
    seen: set[str] = set()
    for family, target in N_ARTICLES.items():
        letter = "S" if family == "switchboard" else "P"
        count = 0
        while count < target:
            cfg = families.FAMILIES[family].sample(rng)
            key = families.FAMILIES[family].part_number(cfg)
            if key in seen:
                continue
            seen.add(key)
            count += 1
            no = f"QC-{letter}{len(articles) + 1:04d}"
            configs[no] = cfg
            articles.append(article_row(no, cfg))
    return articles, configs


USD_SHARE = 0.03  # orders a clerk priced in US dollars (a US customer's PO)
LATE_SHARE = 0.03  # orders typed into the system 2-6 months after the quote
ENTRY_DAYS = (0, 6)  # normally entered within a week


def plant_currency_and_late_entry(cmd: pd.DataFrame, rng) -> tuple[list[str], list[str]]:
    """Two new kinds of mess (Step 4d), drawn after the older ones so those stay identical.

    - currency mix: a `devise` column, CAD on most rows; on ~3% the price (and cost) are
      in US dollars while the price column is still called `..._cad`;
    - late entry: a `date_saisie` column (when the order was typed in), normally within a
      week of the quote; ~3% were typed 2-6 months later, so a monthly export would
      deliver them after their month had been reported.
    """
    n = len(cmd)
    cmd["devise"] = "CAD"
    usd = np.flatnonzero(rng.random(n) < USD_SHARE)
    cmd.loc[usd, "devise"] = "USD"
    for col in ("prix_unitaire_cad", "cout_reel_cad"):
        cmd.loc[usd, col] = (cmd.loc[usd, col] / CAD_PER_USD).round(2)
    submitted = pd.to_datetime(cmd["date_soumission"])
    delay = rng.integers(*ENTRY_DAYS, n)
    late = np.flatnonzero(rng.random(n) < LATE_SHARE)
    delay[late] = rng.integers(60, 181, len(late))
    entered = (submitted + pd.to_timedelta(delay, "D")).clip(upper=pd.Timestamp(config.AS_OF))
    cmd["date_saisie"] = entered.dt.strftime("%Y-%m-%d")
    return list(cmd.loc[usd, "no_commande"]), list(cmd.loc[late, "no_commande"])


def ledger_rows(cmd, blanks, repeat, orphan, usd, late) -> list[dict]:
    """Every planted error of the workbook, in the same form as the North ledger."""

    def row(key, column, kind, detected_by):
        return {"source": "quebec_export", "table": "commandes", "key": key, "column": column,
                "kind": kind, "detected_by": detected_by}  # fmt: skip

    ids = cmd["no_commande"]
    return (
        [row(ids[int(b)], "prix_unitaire_cad", "blank_value", "none (left for Forge)")
         for b in blanks]
        + [row(ids[repeat], None, "repeated_order", "repeated primary key"),
           row(ids[orphan], "no_client", "unknown_client", "orphan reference")]
        + [row(k, "prix_unitaire_cad", "currency_mix", "none yet (Step 5 mapping)") for k in usd]
        + [row(k, "date_saisie", "late_entry", "none yet (Step 5 incidents)") for k in late]
    )  # fmt: skip


def build(seed: int = config.SEED) -> tuple[dict[str, pd.DataFrame], dict]:
    """The three tables (clients, articles, commandes) and the answer key."""
    rng = np.random.default_rng([seed, 7])
    north = synth_erp.build_erp(seed, messy=False)
    fake = Faker("fr_CA")
    fake.seed_instance(seed + 7)

    shared = north["customers"].sample(N_SHARED, random_state=seed)
    clients, crosswalk = [], {}
    for i, (_, c) in enumerate(shared.iterrows()):
        qc_id = f"QC-CL-{i + 1:03d}"
        crosswalk[qc_id] = c["customer_id"]
        clients.append(
            {
                "no_client": qc_id,
                "nom": variant(c["name"], rng),
                "segment": c["segment"],
                "courriel_domaine": c["email_domain"],
            }
        )
    for i in range(N_SHARED, N_CLIENTS):
        name = fake.unique.company()
        domain = "".join(ch for ch in name.lower() if ch.isalnum())[:14] + ".ca"
        clients.append(
            {
                "no_client": f"QC-CL-{i + 1:03d}",
                "nom": name,
                "segment": str(rng.choice(synth_erp.SEGMENTS)),
                "courriel_domaine": domain,
            }
        )

    articles, configs = make_articles(rng)
    prices = commodity.load_prices(seed)
    dates = ORDERS_START + pd.to_timedelta(rng.integers(0, ORDER_DAYS, N_ORDERS), "D")
    orders = []
    for i, date in enumerate(sorted(dates)):
        art = articles[rng.integers(len(articles))]
        cfg = configs[str(art["no_article"])]
        qty = int(rng.choice(QUANTITIES[cfg["product_family"]]))
        index = commodity.prices_on(prices, date)
        years = synth_erp.years_since_start(date)
        plan = cm.expected_unit_cost(cfg, qty, index, years)["total"]
        price = plan * 1.3 * rng.lognormal(0, 0.08) * CAD_PER_USD
        won = rng.random() < 0.4
        # Same hidden rules as North: supplier spread, normal and engineering labor noise,
        # rework and overruns. Control panels carry the largest hidden labor variation.
        actual = cm.actual_unit_cost(cfg, qty, index, rng, years)["total"] if won else None
        orders.append(
            {
                "no_commande": f"QC-CMD-{i + 1:04d}",
                "no_client": clients[rng.integers(N_CLIENTS)]["no_client"],
                "no_article": art["no_article"],
                "quantite": qty,
                "date_soumission": date.strftime("%Y-%m-%d"),
                "prix_unitaire_cad": round(price, 2),
                "statut": "gagnée" if won else "perdue",
                "cout_reel_cad": None if actual is None else round(actual * CAD_PER_USD, 2),
            }
        )
    tables = {
        "clients": pd.DataFrame(clients),
        "articles": pd.DataFrame(articles),
        "commandes": pd.DataFrame(orders),
    }

    # Planted mess, each recorded in the answer key.
    cmd = tables["commandes"]
    blanks = rng.choice(len(cmd), 6, replace=False)
    cmd.loc[blanks, "prix_unitaire_cad"] = None
    repeat = int(rng.integers(len(cmd)))
    orphan = int(rng.integers(len(cmd)))
    cmd.loc[orphan, "no_client"] = "QC-CL-999"
    usd, late = plant_currency_and_late_entry(cmd, rng)
    tables["commandes"] = pd.concat([cmd, cmd.iloc[[repeat]]], ignore_index=True)

    truth = {
        "keys": {
            "clients": ["no_client"],
            "articles": ["no_article"],
            "commandes": ["no_commande"],
        },
        "links": [["commandes", "no_client", "clients"], ["commandes", "no_article", "articles"]],
        "shared_clients": crosswalk,
        "planted": {
            "blank_prices": [cmd.loc[int(b), "no_commande"] for b in blanks],
            "repeated_order": cmd.loc[repeat, "no_commande"],
            "orphan_order": cmd.loc[orphan, "no_commande"],
            "usd_orders": usd,  # priced in US dollars although the column says CAD
            "late_entries": late,  # typed in months after the quote
        },
        "ledger": ledger_rows(cmd, blanks, repeat, orphan, usd, late),
        "articles": configs,  # the English configuration behind each article (evals only)
        "currency": "CAD",
        "cad_per_usd": CAD_PER_USD,
    }
    return tables, truth


def write(tables: dict[str, pd.DataFrame], truth: dict, folder: Path) -> Path:
    """One sheet per table, each with a title line and a blank line above its headers."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "quebec_export.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for name, df in tables.items():
            sheet = name.capitalize()
            pd.DataFrame([[TITLE.format(date=config.AS_OF)]]).to_excel(
                writer, sheet_name=sheet, header=False, index=False
            )
            df.to_excel(writer, sheet_name=sheet, startrow=2, index=False)
    (folder / "truth").mkdir(exist_ok=True)
    (folder / "truth" / "quebec.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
    return path


def generate(seed: int = config.SEED) -> Path:
    tables, truth = build(seed)
    path = write(tables, truth, config.DATA_DIR / "quebec")
    print(f"Wrote {path} ({', '.join(f'{k} {len(v)}' for k, v in tables.items())})")
    return path
