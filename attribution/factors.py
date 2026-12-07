"""
Fama-French daily factors from the Kenneth R. French Data Library.

Two files are used, both daily and both in percent:

    F-F_Research_Data_5_Factors_2x3_daily_CSV.zip   Mkt-RF, SMB, HML, RMW, CMA, RF
    F-F_Momentum_Factor_daily_CSV.zip                Mom

Each CSV starts with a few lines of description, then a header row that begins
with a comma, then one row per day (YYYYMMDD), then a copyright line. The
parser reads the first table only and refuses anything it does not expect, so
a change in the file layout fails loudly instead of shifting columns.

Factor returns are converted to decimals and renamed:

    Mkt-RF -> MKT, Mom -> MOM; SMB, HML, RMW, CMA and RF keep their names.
"""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

import pandas as pd

BASE_URL = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FIVE_FACTOR_ZIP = "F-F_Research_Data_5_Factors_2x3_daily_CSV.zip"
MOMENTUM_ZIP = "F-F_Momentum_Factor_daily_CSV.zip"

RENAME = {"Mkt-RF": "MKT", "Mom": "MOM"}
FACTOR_COLUMNS = ["MKT", "SMB", "HML", "RMW", "CMA", "MOM", "RF"]

# The library marks missing values with -99.99 or -999.
_MISSING = {-99.99, -999.0}
_DATE = re.compile(r"^\d{8}$")
_VINTAGE = re.compile(r"created by using the (\d{6}) CRSP database")


def parse_french_csv(text: str) -> pd.DataFrame:
    """Parse the first table of a French Data Library CSV into decimals.

    Returns a DataFrame indexed by date (DatetimeIndex named "date"), with the
    file's own column names.
    """
    lines = text.splitlines()
    header_at = next((i for i, ln in enumerate(lines) if ln.startswith(",")), None)
    if header_at is None:
        raise ValueError("no header row (a line starting with ',') found")
    columns = [c.strip() for c in lines[header_at].split(",")[1:]]
    if not columns or any(not c for c in columns):
        raise ValueError(f"malformed header row: {lines[header_at]!r}")

    dates, rows = [], []
    for ln in lines[header_at + 1:]:
        cells = [c.strip() for c in ln.split(",")]
        if not _DATE.match(cells[0]):
            break  # end of the first table (blank line, copyright, or next table)
        if len(cells) != len(columns) + 1:
            raise ValueError(f"row {cells[0]}: {len(cells) - 1} values, expected {len(columns)}")
        values = [float(c) for c in cells[1:]]
        if any(v in _MISSING for v in values):
            raise ValueError(f"row {cells[0]}: missing-value marker in the data")
        dates.append(cells[0])
        rows.append(values)
    if not rows:
        raise ValueError("header found but no data rows follow it")

    index = pd.DatetimeIndex(pd.to_datetime(dates, format="%Y%m%d"), name="date")
    if not index.is_monotonic_increasing or index.has_duplicates:
        raise ValueError("dates are not strictly increasing")
    return pd.DataFrame(rows, index=index, columns=columns) / 100.0


def vintage(text: str) -> str | None:
    """The CRSP vintage the file was built from, e.g. '202609'."""
    m = _VINTAGE.search(text)
    return m.group(1) if m else None


def read_zip(path: Path) -> tuple[pd.DataFrame, str | None]:
    """Parse the single CSV inside one of the library's zip files."""
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1:
            raise ValueError(f"{path.name}: expected one CSV, found {names}")
        text = z.read(names[0]).decode("latin-1")
    return parse_french_csv(text), vintage(text)


def load_factors(directory: Path) -> tuple[pd.DataFrame, str | None]:
    """Five factors, momentum and the risk-free rate on the days both files cover.

    Returns (factors, vintage). Columns are FACTOR_COLUMNS, in decimals.
    """
    five, v5 = read_zip(directory / FIVE_FACTOR_ZIP)
    mom, vm = read_zip(directory / MOMENTUM_ZIP)
    if v5 != vm:
        raise ValueError(f"factor files come from different vintages: {v5} and {vm}")
    df = five.join(mom, how="inner").rename(columns=RENAME)
    missing = set(FACTOR_COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"factor columns missing: {sorted(missing)}")
    return df[FACTOR_COLUMNS], v5


def download(directory: Path, session=None) -> None:
    """Fetch both zip files into `directory` (overwrites)."""
    import requests

    directory.mkdir(parents=True, exist_ok=True)
    s = session or requests.Session()
    for name in (FIVE_FACTOR_ZIP, MOMENTUM_ZIP):
        r = s.get(BASE_URL + name, timeout=60)
        r.raise_for_status()
        zipfile.ZipFile(io.BytesIO(r.content))  # fail here on a non-zip response
        (directory / name).write_bytes(r.content)
