"""Read the raw source tables, without ever changing them."""

import sqlite3
from pathlib import Path

import pandas as pd


def load_sqlite(path: Path) -> dict[str, pd.DataFrame]:
    """Read every table of a SQLite file into DataFrames.

    The file is opened read-only (`mode=ro`), so Foundation can never modify
    the source system, the same access a real ERP integration should get.
    """
    if not Path(path).exists():
        raise FileNotFoundError(f"{path} not found. Run `uv run quote-desk generate` first.")
    uri = f"file:{Path(path).as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        names = [
            row[0]
            for row in conn.execute(
                "select name from sqlite_master where type = 'table' order by name"
            )
        ]
        return {name: pd.read_sql_query(f'select * from "{name}"', conn) for name in names}


def load_csv_folder(folder: Path) -> dict[str, pd.DataFrame]:
    """Read every CSV in a folder; the file name (without .csv) is the table name."""
    return {csv.stem: read_csv(csv) for csv in sorted(Path(folder).glob("*.csv"))}


SQLITE_SUFFIXES = {".sqlite", ".sqlite3", ".db"}
EXCEL_SUFFIXES = {".xlsx", ".xlsm"}


NUMBER_OR_DATE = r"^\s*[-+]?[\d.,]+\s*$|^\d{4}-\d{2}-\d{2}"


def is_text_row(row: pd.Series) -> bool:
    """A possible header: every filled cell is a word (no number, no date), none repeated."""
    cells = row.dropna().astype(str).str.strip()
    return bool(len(cells)) and not cells.str.match(NUMBER_OR_DATE).any() and cells.is_unique


def header_row(raw: pd.DataFrame) -> int:
    """The row that holds the column names: the fullest text-only row (earliest on a tie).

    A title line ("Export | 2026-11-20") has fewer cells or a date in it; data rows have
    numbers. Limit: on a one-column sheet a title line and the header look alike, so
    the first one wins (audit 4a). No text-only row at all: row 0.
    """
    filled = raw.notna().sum(axis=1)
    text = [i for i in range(len(raw)) if is_text_row(raw.iloc[i])]
    if not text:
        return 0
    return max(text, key=lambda i: (filled.iloc[i], -i))


def read_excel(path: Path) -> dict[str, pd.DataFrame]:
    """Every sheet of a workbook as a table of text (the sheet name, lowercase, is the
    table name), with its header row found automatically."""
    tables = {}
    for sheet, raw in pd.read_excel(path, sheet_name=None, header=None, dtype=str).items():
        raw = raw.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
        if raw.empty:
            continue
        top = header_row(raw)
        df = raw.iloc[top + 1 :].reset_index(drop=True)
        df.columns = [str(c).strip() for c in raw.iloc[top]]
        tables[str(sheet).strip().lower()] = df
    return tables


def read_csv(path: Path) -> pd.DataFrame:
    """Read one CSV as text; only truly empty cells count as missing."""
    return pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""])


def load_source(path) -> dict[str, pd.DataFrame]:
    """Load any supported source: a folder of CSVs, one CSV, an Excel workbook, or SQLite."""
    path = Path(path)
    if path.is_dir():
        tables = load_csv_folder(path)
    elif path.suffix.lower() == ".csv":
        tables = {path.stem: read_csv(path)}
    elif path.suffix.lower() in SQLITE_SUFFIXES:
        tables = load_sqlite(path)
    elif path.suffix.lower() in EXCEL_SUFFIXES:
        tables = read_excel(path)
    else:
        raise ValueError(f"{path}: expected a folder of CSVs, a .csv, an Excel or a SQLite file")
    if not tables:
        raise ValueError(f"{path}: no tables found")
    return tables
