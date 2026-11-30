"""A no-LLM extractor built from regular expressions.

It serves two purposes: it is the keyless "fake" model behind the public demo and the
tests, and it is the `rules` baseline every LLM must beat in Step 7. It understands the
common shorthand estimators see ("75kva 3ph 600-208/120 alum NEMA3R, qty 4").
"""

import json
import re
from typing import Any

# A number not glued to another number by "/", "x", "-" or "." (so the 120 of 208/120 or
# the 8 of 24x20x8 is never read as a quantity). Thousands separators are allowed.
NUMBER = r"(?<![\d/x.,-])(\d{1,3}(?:,\d{3})+|\d+)"
KVA = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*-?\s*kva", re.I)
QTY = re.compile(
    r"(?:qty|quantity)\s*[:=]?\s*(\d+)"
    rf"|{NUMBER}\s*(?:units?|pcs|pieces|x\b|enclosures?|transformers?|xfmrs?|cabinets?"
    r"|panel\s*boards?|panels?)"
    r"|\bx\s*(\d+)",
    re.I,
)
AMPS = re.compile(r"\b(100|125|225|400|600|800)\s*-?\s*(?:a|amps?)\b", re.I)
CIRCUITS = re.compile(r"\b(18|24|30|42|54|66|84)\s*-?\s*(?:ckt|circuits?|cct|spaces?)\b", re.I)
PANEL_VOLTS = re.compile(r"\b(120/240|208Y?/120|480Y?/277|600Y?/347)(?:\s*v(?:olts?)?)?\b", re.I)
# "panelboard", "pnlbd", or a bare "panel" right after an amp rating ("400 amp panel"):
# a "back panel" (enclosure) or a "control panel" is not a panelboard.
PANEL = re.compile(
    r"panel\s*-?\s*boards?|\bpnlbd\b|\b(?:100|125|225|400|600|800)\s*-?\s*(?:a|amps?)\s+panels?\b",
    re.I,
)
PHASE = re.compile(r"\b([13]|single|three)\s*-?\s*(?:ph|phase)\b", re.I)
PHASE_WORDS = {"single": "1", "three": "3"}
VOLTAGES = re.compile(r"\b(480|600|4160)\s*v?\s*(?:-|to|/|\s)\s*(208/120|480/277|600/347)", re.I)
NEMA = re.compile(r"nema\s*-?\s*(1|3r|4|12)\b", re.I)
SIZE = re.compile(r"\b(\d{2})\s*x\s*(\d{2})\s*x\s*(\d{1,2})\b", re.I)
GAUGE = re.compile(r"\b(12|14|16)\s*(?:ga|gauge)\b", re.I)
K_FACTOR = re.compile(r"\bk\s*-?\s*(1|4|13)\b", re.I)


def first(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    return next((g for g in match.groups() if g), None) if match else None


def quantity(text: str) -> int:
    """How many the line asks for; 1 if it does not say."""
    return int((first(QTY, text) or "1").replace(",", ""))


def winding(text: str) -> str | None:
    # Abbreviations only in capitals: "AL"/"CU" are windings, "Al" in "Hi Al," is a name.
    if re.search(r"\b(alum|aluminum|aluminium)\b", text, re.I) or re.search(r"\bAL\b", text):
        return "aluminum"
    if re.search(r"\bcopper\b", text, re.I) or re.search(r"\b(CU|Cu)\b", text):
        return "copper"
    return None


def nema(text: str) -> str | None:
    value = first(NEMA, text)
    return f"NEMA {value.upper()}" if value else None


def transformer_line(text: str) -> dict[str, Any]:
    volts = VOLTAGES.search(text)
    k = first(K_FACTOR, text)
    phase = first(PHASE, text)
    phase = PHASE_WORDS.get(phase.lower(), phase) if phase else None
    kva = first(KVA, text)
    return {
        "family": "transformer",
        "quantity": quantity(text),
        "config": {
            "kva": float(kva.replace(",", "")) if kva else None,
            "primary_v": int(volts.group(1)) if volts else None,
            "secondary_v": volts.group(2) if volts else None,
            "phase": int(phase) if phase else None,
            "winding": winding(text),
            "k_factor": int(k) if k else None,
            "enclosure": nema(text),
            "efficiency": "premium" if re.search(r"premium", text, re.I) else None,
        },
    }


def enclosure_line(text: str) -> dict[str, Any]:
    size = SIZE.search(text)
    gauge = first(GAUGE, text)
    finish = next(
        (f for f in ("powder white", "powder gray", "galvanized") if f in text.lower()), None
    )
    return {
        "family": "enclosure",
        "quantity": quantity(text),
        "config": {
            "size": "x".join(size.groups()) if size else None,
            "gauge": int(gauge) if gauge else None,
            "finish": finish,
            "nema_rating": nema(text),
        },
    }


def panel_voltage(text: str) -> str | None:
    """'208/120' and '208Y/120' are the same system; the catalog writes the Y."""
    value = first(PANEL_VOLTS, text)
    if not value:
        return None
    return value if value == "120/240" else value.upper().replace("Y", "").replace("/", "Y/")


def panelboard_line(text: str) -> dict[str, Any]:
    amps, circuits = first(AMPS, text), first(CIRCUITS, text)
    phase = first(PHASE, text)
    phase = PHASE_WORDS.get(phase.lower(), phase) if phase else None
    main = None
    if re.search(r"main\s*lugs?|\bmlo\b", text, re.I):
        main = "main lugs"
    elif re.search(r"main\s*(?:breaker|bkr|cb)|\bmcb\b", text, re.I):
        main = "main breaker"
    mounting = next((m for m in ("surface", "flush") if m in text.lower()), None)
    return {
        "family": "panelboard",
        "quantity": quantity(text),
        "config": {
            "amps": int(amps) if amps else None,
            "voltage": panel_voltage(text),
            "phase": int(phase) if phase else None,
            "circuits": int(circuits) if circuits else None,
            "main_device": main,
            "bus_material": winding(text),
            "mounting": mounting,
        },
    }


def extract_lines(body: str) -> list[dict[str, Any]]:
    """One RFQ line per text line that names a transformer (kVA), a panelboard or an
    enclosure. Switchboards and control panels are left to the model (rules baseline)."""
    lines = []
    for text in body.splitlines():
        if PANEL.search(text) and not KVA.search(text):
            lines.append(panelboard_line(text))
        elif KVA.search(text) or re.search(r"transformer|xfmr", text, re.I):
            lines.append(transformer_line(text))
        elif re.search(r"enclosure|cabinet|\bbox\b", text, re.I):
            lines.append(enclosure_line(text))
    return lines


def rules_extract(body: str) -> str:
    """Return the extraction as JSON text, exactly like an LLM would."""
    return json.dumps({"lines": extract_lines(body)})
