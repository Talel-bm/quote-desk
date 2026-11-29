"""The acquired Québec plant's ERP export: a new source in a new format (Step 4 slice).

    uv run quote-desk generate-quebec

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
from quote_desk.generate import commodity, synth_erp
from quote_desk.generate import cost_model as cm

CAD_PER_USD = 1.37  # synthetic, fixed (a real build would use FRED DEXCAUS)
N_CLIENTS, N_SHARED, N_ORDERS, N_ITEMS = 30, 10, 250, 40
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

    catalog = north["items"][north["items"]["item_type"] == "finished"]
    picked = catalog.sample(N_ITEMS, random_state=seed)
    articles, configs = [], {}
    for i, (_, item) in enumerate(picked.iterrows()):
        no = f"QC-{'T' if item['product_family'] == 'transformer' else 'B'}{i + 1:04d}"
        configs[no] = synth_erp.item_config(item)
        transformer = item["product_family"] == "transformer"
        articles.append(
            {
                "no_article": no,
                "famille": "transformateur" if transformer else "boîtier",
                "kva": item["kva"] if transformer else None,
                "enroulement": {"copper": "cuivre", "aluminum": "aluminium"}.get(item["winding"])
                if transformer
                else None,
                "dimensions_mm": None
                if transformer
                else "x".join(str(round(float(x) * 25.4)) for x in str(item["size"]).split("x")),
            }
        )

    prices = commodity.load_prices(seed)
    dates = pd.to_datetime("2025-06-01") + pd.to_timedelta(rng.integers(0, 500, N_ORDERS), "D")
    orders = []
    for i, date in enumerate(sorted(dates)):
        art = articles[rng.integers(N_ITEMS)]
        qty = int(rng.choice([1, 2, 3, 5, 10]))
        plan = cm.expected_unit_cost(
            configs[str(art["no_article"])],
            qty,
            commodity.prices_on(prices, date),
            synth_erp.years_since_start(date),
        )["total"]
        price = plan * 1.3 * rng.lognormal(0, 0.08) * CAD_PER_USD
        won = rng.random() < 0.4
        orders.append(
            {
                "no_commande": f"QC-CMD-{i + 1:04d}",
                "no_client": clients[rng.integers(N_CLIENTS)]["no_client"],
                "no_article": art["no_article"],
                "quantite": qty,
                "date_soumission": date.strftime("%Y-%m-%d"),
                "prix_unitaire_cad": round(price, 2),
                "statut": "gagnée" if won else "perdue",
                "cout_reel_cad": round(plan * rng.lognormal(0.05, 0.1) * CAD_PER_USD, 2)
                if won
                else None,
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
        },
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
