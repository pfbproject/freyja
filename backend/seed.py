"""Build data/stock.db (schema v2) with small synthetic test data:
two own companies, a supplier, a customer, a few parts, stock, reorder
rules, and one sent purchase order partly received (so qty on order shows).

Usage:
    python seed.py --force      # --force needed if data/stock.db exists (backup kept)
"""
import sys

from migrate_common import fresh_db


def build(force: bool):
    conn = fresh_db(force)
    conn.executescript("""
    INSERT INTO trd (code, name, role) VALUES ('12A', 'Company IRE', 'O'), ('22B', 'Company FR', 'O');
    INSERT INTO trd (code, name, role, lead, coef, mail) VALUES ('SUP1', 'Tube Supplier Ltd', 'S', 10, 1.08, 'orders@tube.example');
    INSERT INTO trd (code, name, role) VALUES ('CUS1', 'Customer One', 'CS');

    INSERT INTO loc (trd, code, full, name, type, cur) VALUES
      (1, 'W1', '12AW1', 'Warehouse Dublin', 'WH', 'EUR'),
      (1, 'W4', '12AW4', 'Warehouse Belfast', 'WH', 'GBP'),
      (2, 'W1', '22BW1', 'Entrepôt Lyon', 'WH', 'EUR'),
      (3, 'SF1', 'SUP1SF1', 'Supplier plant', 'SF', 'EUR'),
      (4, 'ST1', 'CUS1ST1', 'Customer site', 'ST', 'EUR'),
      (4, 'CS1', 'CUS1CS1', 'Consignment at customer', 'CS', 'EUR');

    INSERT INTO par (sku, name, ctg, brd, des, sku2, uni, lvl) VALUES
      ('T1215', 'Tube inox 12x15', 'Tubes', 'INOX BELMONT', 'Stainless tube 12x15 mm', 'C-1215', 'm', 'A'),
      ('T1220', 'Tube inox 12x20', 'Tubes', 'INOX BELMONT', 'Stainless tube 12x20 mm', NULL, 'm', 'B'),
      ('V1000', 'Valve 1000', 'Valves', 'ACME', 'Ball valve DN10', 'CV-1000', 'u', 'A');

    INSERT INTO psu (sku, trd, ref, lead, fdef) VALUES
      ('T1215', 3, 'TB-1215', NULL, 1),
      ('T1220', 3, 'TB-1220', 12, 1);

    INSERT INTO prc (side, sku, trd, base, price, cur) VALUES
      ('P', 'T1215', 3, 'FIX', 1.10, 'EUR'),
      ('P', 'T1220', 3, 'FIX', 1.25, 'EUR');

    INSERT INTO stk (sku, own, loc, qty, val, bin, dti) VALUES
      ('T1215', 1, 1, 40.5, 1.1880, 'A-01', date('now', '-20 days')),
      ('T1215', 1, 1, 12,   1.1880, 'A-02', date('now', '-200 days')),
      ('T1220', 1, 2, 8,    1.3500, 'G-20', date('now', '-5 days')),
      ('V1000', 1, 1, 3,    12.75,  '3A01', date('now', '-400 days')),
      ('V1000', 2, 3, 15,   13.10,  'P-07', date('now', '-30 days')),
      ('V1000', 1, 6, 4,    12.75,  NULL,   date('now', '-60 days'));

    INSERT INTO res (sku, loc, res, par1, par2) VALUES
      ('T1215', 1, 31, 150, 300),
      ('T1220', 2, 21, 10, 50),
      ('V1000', 1, 11, 5, 0);

    INSERT INTO orh (type, stat, trd, own, cur, dcrea, dsent) VALUES
      ('PO', 'PARTIAL', 3, 1, 'EUR', date('now', '-15 days'), date('now', '-14 days'));
    INSERT INTO orl (orh, line, sku, loc, qty, price, dexp, dneed) VALUES
      (1, 1, 'T1215', 1, 100, 1.10, date('now', '+3 days'), date('now', '+1 days'));
    INSERT INTO mvh (type, trd, loc, ddoc) VALUES ('RS', 3, 1, date('now', '-2 days'));
    INSERT INTO mvl (mvh, line, orl, sku, qty, val, bin, finv) VALUES (1, 1, 1, 'T1215', 40, 1.188, 'A-01', 1);
    """)
    conn.commit()
    conn.close()
    print("Seeded synthetic test data.")


if __name__ == "__main__":
    build(force="--force" in sys.argv)
