"""Load data from a folder of CSVs (e.g. exported from Excel) into data/stock.db
(schema v2).

Usage:
    python migrate_from_csv.py /path/to/folder [--force]

--force is required when data/stock.db already exists (a timestamped backup
is kept). The folder must contain five CSV files with these headers in row 1
(same field names as the dictionary; links use codes, not ids):

    TRD.csv  code, name, role, lead, mail, coef             (role = letters, e.g. CS - see cod trd.role)
    LOC.csv  trd, code, name, type, cur                    (trd = third party code)
    PAR.csv  sku, name, ctg, brd, des, sku2, uni, lvl
    STK.csv  sku, own, loc, qty, val, bin, dti, dto        (own = third party code, loc = full code e.g. 12AW2)
    RES.csv  sku, loc, res, par1 ... par8                  (loc = full code)

Roles: O own company, C customer, S supplier, M subcontractor, T carrier & services,
P prospect - any order / case, e.g. "sc" is stored as "CS".
"""
import csv
import sys
from pathlib import Path

from migrate_common import build_db

REQUIRED = {
    "TRD.csv": ["code", "name", "role"],
    "LOC.csv": ["trd", "code"],
    "PAR.csv": ["sku", "name"],
    "STK.csv": ["sku", "own", "loc", "qty"],
    "RES.csv": ["sku", "loc", "res"],
}


def read_csv_rows(path: Path, expected_cols: list) -> list:
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = [c for c in expected_cols if c not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit(f"{path.name}: missing column(s) {missing} - found {reader.fieldnames}")
        return list(reader)


def migrate(folder: str, force: bool):
    folder_path = Path(folder)
    if not folder_path.is_dir():
        raise SystemExit(f"Not a folder: {folder}")
    missing_files = [name for name in REQUIRED if not (folder_path / name).exists()]
    if missing_files:
        raise SystemExit(f"Missing file(s) in {folder_path}: {missing_files}")
    rows = {name: read_csv_rows(folder_path / name, cols) for name, cols in REQUIRED.items()}
    build_db(rows["TRD.csv"], rows["LOC.csv"], rows["PAR.csv"], rows["STK.csv"], rows["RES.csv"], force=force)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--force"]
    if len(args) != 1:
        print(__doc__)
        sys.exit(1)
    migrate(args[0], force="--force" in sys.argv)
