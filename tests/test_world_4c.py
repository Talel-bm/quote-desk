"""Step 4c: panelboards (North), switchboards and control panels (Québec), sized shop."""

import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from quote_desk.evals import intake_eval
from quote_desk.forge import should_cost
from quote_desk.generate import cost_model as cm
from quote_desk.generate import families, quebec, shop, synth_erp
from quote_desk.generate.families import control_panel, panelboard, switchboard
from quote_desk.intake.rules import extract_lines
from quote_desk.products.families import FAMILIES as SCHEMAS

REQUIRED = ["FIELDS", "sample", "part_number", "description", "materials", "bom", "routing",
            "unusual_options", "material_extra", "hardware_kit"]  # fmt: skip


@pytest.fixture(scope="module")
def world():
    return synth_erp.build_world(seed=7, n_jobs=600, messy=False)


# --- Every family module: same parts, and agrees with the request schemas -----------
@pytest.mark.parametrize("name", list(families.FAMILIES))
def test_family_module_has_every_part(name):
    module = families.FAMILIES[name]
    assert all(hasattr(module, part) for part in REQUIRED)


@pytest.mark.parametrize("name", list(families.FAMILIES))
def test_generator_fields_are_the_request_schema_fields(name):
    assert set(families.FAMILIES[name].FIELDS) == set(SCHEMAS[name].model_fields)


@pytest.mark.parametrize("name", list(families.FAMILIES))
def test_every_sampled_config_is_a_valid_request(name):
    """What the plant builds must be something a customer can ask for (and vice versa
    for the option lists): 300 samples per family validate against the schema."""
    rng = np.random.default_rng(1)
    module = families.FAMILIES[name]
    for _ in range(300):
        cfg = module.sample(rng)
        SCHEMAS[name].model_validate({k: cfg[k] for k in module.FIELDS})
        assert all(cm.component_price(p, {"copper": 9.0, "aluminum": 2.5,
                                          "electrical_steel": 2.0}) > 0
                   for p, _, _ in module.bom(cfg))  # fmt: skip


# --- Hand-checked bills of materials --------------------------------------------------
PANEL = {"product_family": "panelboard", "amps": 225, "voltage": "208Y/120", "phase": 3,
         "circuits": 42, "main_device": "main breaker", "bus_material": "copper",
         "mounting": "surface"}  # fmt: skip


def test_panelboard_bom_hand_checked():
    lines = {p: (q, u) for p, q, u in panelboard.bom(PANEL)}
    assert lines["BUS-CU"][0] == pytest.approx(0.045 * 225**0.9 * 1.25)
    assert lines["SHEET"] == (pytest.approx(18 + 0.45 * 42), "kg")
    assert lines["BRK-B120"] == (34, "ea")  # 80% of 42 circuits, rounded
    assert lines["BRK-M225"] == (1, "ea")
    assert lines["HW-M"] == (1, "ea")
    assert panelboard.part_number(PANEL) == "PB-225A-208Y120-3P-42C-MB-CU-S"


def test_main_lugs_board_buys_no_main_breaker_and_480v_uses_dear_breakers():
    cfg = PANEL | {"main_device": "main lugs", "voltage": "480Y/277", "bus_material": "aluminum"}
    parts = {p for p, _, _ in panelboard.bom(cfg)}
    assert parts == {"BUS-AL", "SHEET", "BRK-B480", "HW-M"}


def test_catalog_rows_with_float_amps_still_name_the_breaker():
    """Never again (4c): amps read back from the catalog as 100.0 made 'BRK-M100.0'."""
    assert panelboard.main_breaker(PANEL | {"amps": 100.0}) == "BRK-M100"


def test_switchboard_feeders_hand_checked():
    cfg = {"product_family": "switchboard", "sb_amps": 1600, "sections": 3,
           "bus_material": "copper", "sb_main": "main breaker", "metering": "digital",
           "kaic": 65}  # fmt: skip
    lines = {p: q for p, q, _ in switchboard.bom(cfg)}
    assert lines["SBF-400"] == 10  # 4 per section, minus 2 for the main section
    assert lines["SBM-1600"] == 1 and lines["MTR-DIG"] == 1
    assert lines["SHEET"] == 420.0


def test_control_panel_bom_hand_checked():
    cfg = {"product_family": "control_panel", "io_points": 64, "plc_size": "compact",
           "starters": 0, "drives": 2, "hmi": "none", "panel_nema": "NEMA 12"}  # fmt: skip
    lines = {p: q for p, q, _ in control_panel.bom(cfg)}
    assert lines["IO-16"] == 4 and lines["PLC-COMPACT"] == 1 and lines["VFD-10HP"] == 2
    assert "STR-NEMA" not in lines and "HMI-7" not in lines


def test_engineered_families_carry_more_hidden_labor_variation():
    sigmas = {n: getattr(m, "EXTRA_LABOR_SIGMA", 0.0) for n, m in families.FAMILIES.items()}
    assert sigmas["control_panel"] > sigmas["switchboard"] > 0
    assert sigmas["transformer"] == sigmas["enclosure"] == sigmas["panelboard"] == 0


# --- North world ------------------------------------------------------------------------
def test_adding_a_family_leaves_earlier_catalog_items_unchanged():
    two = synth_erp.make_catalog(np.random.default_rng(3), {"transformer": 300, "enclosure": 100})
    three = synth_erp.make_catalog(np.random.default_rng(3))
    assert three["product_family"].value_counts().to_dict() == synth_erp.FAMILY_TARGETS
    pd.testing.assert_frame_equal(two, three.iloc[:400][two.columns])


def test_north_buys_only_what_its_catalog_uses(world):
    tables, _ = world
    components = set(tables["items"].query("item_type == 'component'")["part_number"])
    assert components == set(tables["boms"]["component_part"])
    assert not {p for p in components if p.split("-")[0] in ("SBM", "SBF", "PLC", "IO", "VFD")}


def test_panelboards_are_about_a_fifth_of_quotes(world):
    tables, _ = world
    family = tables["jobs"]["part_number"].map(
        tables["items"].set_index("part_number")["product_family"]
    )
    assert 0.12 < (family == "panelboard").mean() < 0.28
    assert set(family) == set(families.NORTH)


def test_capacity_sizing_hand_checked():
    """One 2-unit job of a part with 10 h of test per unit: 2 x 2**-0.15 x 10 h, x 0.5
    hit rate, over the history's weeks, / 0.88 load, rounded to 5 h (min 5)."""
    item = pd.Series(
        {
            "product_family": "transformer",
            "kva": 75.0,
            "primary_v": 480,
            "secondary_v": "208/120",
            "phase": 3,
            "winding": "copper",
            "k_factor": 1,
            "enclosure": "NEMA 1",
            "efficiency": "DOE 2016",
        }  # fmt: skip
    )
    stream = [(None, item, 2)] * 400
    capacity = synth_erp.size_capacity(stream, pd.DataFrame())
    for wc in shop.WORK_CENTERS:
        hours = sum(
            labor * 2 * 2**cm.LEARNING_EXPONENT
            for op, labor, _ in cm.routing(synth_erp.item_config(item))
            if shop.OPERATION_WC[op] == wc
        )
        expected = 400 * hours * 0.5 / synth_erp.HISTORY_WEEKS / 0.88
        assert capacity[wc] == max(5.0, 5 * round(expected / 5))
    assert capacity["WC-WIRE"] == 5.0  # no transformer work there: the minimum


def test_work_center_table_reports_the_sized_hours(world):
    tables, truth = world
    wc = tables["work_centers"].set_index("wc_id")["weekly_hours"]
    weekly = truth["wc_week"].query("regular_capacity > 0").groupby("wc_id")["regular_capacity"]
    assert (weekly.max() == wc.reindex(weekly.max().index)).all()


def test_world_invariants_still_hold(world):
    from quote_desk.generate import world_check

    tables, truth = world
    assert all(world_check.invariants(tables, truth).values())


# --- Québec ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def qc():
    return quebec.build()


def test_quebec_builds_only_its_own_families(qc):
    tables, truth = qc
    assert set(tables["articles"]["famille"]) == set(quebec.FAMILLE.values())
    assert {c["product_family"] for c in truth["articles"].values()} == set(families.QUEBEC)


def test_quebec_columns_are_french_and_family_specific(qc):
    tables, _ = qc
    a = tables["articles"]
    sb = a[a["famille"] == "tableau de distribution"]
    assert set(sb["barres"]) <= {"cuivre", "aluminium"} and sb["points_es"].isna().all()
    cp = a[a["famille"] == "panneau de commande"]
    assert set(cp["automate"]) <= {"micro", "compact", "modulaire"}
    assert cp["amperage_a"].isna().all()


def test_quebec_costs_only_for_won_orders(qc):
    tables, _ = qc
    c = tables["commandes"]
    won = c["statut"] == "gagnée"
    assert c.loc[won, "cout_reel_cad"].notna().all() and c.loc[~won, "cout_reel_cad"].isna().all()


# --- Forge ------------------------------------------------------------------------------
def test_should_cost_prices_bus_bar_on_the_metal_index():
    """Never again (4c): Forge priced only CU-COND / AL-COND / ESTEEL on an index, so a
    panelboard's copper bus would have cost $0 in should-cost."""
    items = pd.DataFrame(
        {"part_number": ["PB-1"], "product_family": ["panelboard"], "kva": [None],
         "size": [None], "amps": [225], "std_cost": [None]}
    )  # fmt: skip
    boms = pd.DataFrame({"parent_part": ["PB-1"], "component_part": ["BUS-CU"], "qty": [10.0]})
    prices = pd.DataFrame(
        {
            "month": ["2025-01", "2025-01"],
            "metal": ["copper", "electrical_steel"],
            "usd_per_kg": [9.0, 2.0],
        }  # fmt: skip
    )
    pos = pd.DataFrame(
        {"part_number": ["SHEET"], "unit_price": [0.84], "order_date": ["2025-01-05"]}
    )
    plan = should_cost.planning(items, boms, pd.DataFrame({"part_number": ["PB-1"],
                                "labor_hours": [1.0]}), prices, pos)  # fmt: skip
    assert should_cost.material_cost(plan, "PB-1", "2025-02-10") == pytest.approx(90.0)


# --- Intake ------------------------------------------------------------------------------
FROZEN_HASH = "4c31c0f87236fd8760c3f1ad06a1a15336c5e2123a20f9c8c8317ddf4bc03229"


def test_intake_eval_sets_are_frozen():
    """Never again: the intake held-out set (opened once in 7a) must not change when the
    world gains families; the hash is the one measured on main before Step 4c."""
    sets = {
        "dev": intake_eval.build_set(intake_eval.DEV_SEED),
        "heldout": intake_eval.build_set(intake_eval.HELDOUT_SEED),
    }
    digest = hashlib.sha256(json.dumps(sets, sort_keys=True, default=str).encode()).hexdigest()
    assert digest == FROZEN_HASH


@pytest.mark.parametrize(
    "text, family, config",
    [
        ("Please quote 3 panelboards 225A 208/120 3ph 42 circuit main breaker copper bus surface",
         "panelboard", {"amps": 225, "voltage": "208Y/120", "phase": 3, "circuits": 42,
                        "main_device": "main breaker", "bus_material": "copper",
                        "mounting": "surface"}),
        ("2 x 400 amp panel 480Y/277 54 ckt MLO aluminum flush", "panelboard",
         {"amps": 400, "voltage": "480Y/277", "phase": None, "circuits": 54,
          "main_device": "main lugs", "bus_material": "aluminum", "mounting": "flush"}),
    ],
)  # fmt: skip
def test_rules_read_panelboards_exactly(text, family, config):
    (line,) = extract_lines(text)
    assert line["family"] == family and line["config"] == config


def test_back_panel_and_control_panel_are_not_panelboards():
    """Never again (4c): a bare 'panel' made both read as panelboards."""
    assert [x["family"] for x in extract_lines("qty 2 enclosure 24x20x8 with back panel")] == [
        "enclosure"
    ]
    assert extract_lines("control panel 64 IO with 2 drives") == []


# --- Never again: Step 4c audit ----------------------------------------------------------
def test_adjusted_cost_uses_the_material_share_per_unit():
    """Audit B3: job material / unit cost made the share ~ qty x the real share, so a
    3-unit job's cost was moved ~3x as much as its metal moved."""
    from quote_desk.forge.baseline import adjusted_cost

    prices = pd.DataFrame(
        {"month": ["2025-01", "2025-02"], "metal": ["copper", "copper"], "usd_per_kg": [10.0, 11.0]}
    )
    job = pd.Series({"actual_unit_cost": 1000.0, "actual_material_cost": 1200.0, "quantity": 3,
                     "winding": "copper", "quote_date": "2025-01-15"})  # fmt: skip
    # 400 of each unit's 1000 is material; copper +10% -> +40.
    assert adjusted_cost(job, prices, "2025-02") == pytest.approx(1040.0)


def test_a_panelboard_is_not_moved_with_its_small_copper_bus():
    from quote_desk.forge.baseline import adjusted_cost

    prices = pd.DataFrame(
        {"month": ["2025-01", "2025-02"], "metal": ["copper", "copper"], "usd_per_kg": [10.0, 20.0]}
    )
    job = pd.Series(
        {"actual_unit_cost": 1000.0, "actual_material_cost": 700.0, "quantity": 1,
         "winding": None, "bus_material": "copper", "quote_date": "2025-01-15"}
    )  # fmt: skip
    assert adjusted_cost(job, prices, "2025-02") == 1000.0


def test_blank_breaker_quantity_is_filled_from_boards_with_the_same_circuits():
    """Audit B4: filled by amps only, an 84-circuit board got 34 breakers instead of 67."""
    items = pd.DataFrame(
        {
            "part_number": ["A", "B", "C"],
            "product_family": ["panelboard"] * 3,
            "kva": [None] * 3,
            "size": [None] * 3,
            "amps": [800, 800, 800],
            "circuits": [42, 84, 84],
        }  # fmt: skip
    )
    boms = pd.DataFrame(
        {
            "parent_part": ["A", "B", "C"],
            "component_part": ["BRK-B480"] * 3,
            "qty": [34.0, 67.0, None],
        }  # fmt: skip
    )
    filled = should_cost.fill_missing_quantities(items, boms)
    assert filled.loc[2, "qty"] == 67.0


def test_quebec_pieces_get_a_supplier_spread_too():
    """Audit R2: only metal prices were spread, so a control panel (98% pieces) had
    actual material = plan within 0.2%."""
    cfg = {"product_family": "control_panel", "io_points": 64, "plc_size": "compact",
           "starters": 4, "drives": 2, "hmi": "7 in", "panel_nema": "NEMA 12"}  # fmt: skip
    prices = {"copper": 9.0, "aluminum": 2.5, "electrical_steel": 2.0}
    rng = np.random.default_rng(0)
    plan = cm.expected_unit_cost(cfg, 1, prices)["material"]
    ratios = [cm.actual_unit_cost(cfg, 1, prices, rng)["material"] / plan for _ in range(400)]
    assert np.std(ratios) > 0.03


def test_panel_voltage_with_a_v_suffix_is_read():
    (line,) = extract_lines("1 panelboard 225A 208Y/120V 42 circuit")
    assert line["config"]["voltage"] == "208Y/120"


def test_a_quebec_family_names_why_an_estimator_must_price_it():
    from quote_desk.core.quote import RFQLine
    from quote_desk.forge.baseline import price_line

    history = pd.DataFrame(columns=["product_family", "is_outlier", "actual_unit_cost",
                                    "actual_material_cost"])  # fmt: skip
    with pytest.raises(ValueError, match="no past North jobs.*estimator"):
        price_line(RFQLine(family="switchboard", quantity=1, config={}), history,
                   pd.DataFrame(), "2026-10")  # fmt: skip
