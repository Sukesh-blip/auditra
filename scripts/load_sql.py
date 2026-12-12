"""Create Auditra SQL schema and load vendors, POs, deliveries and extracted invoices."""
import datetime as dt
import json
import struct
import time
from pathlib import Path

import pyodbc
from azure.identity import DefaultAzureCredential

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def load_env():
    env = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"')
    return env


ENV = load_env()


def connect():
    for attempt in range(6):
        try:
            tok = DefaultAzureCredential().get_token("https://database.windows.net/.default").token
            raw = tok.encode("utf-16-le")
            ts = struct.pack(f"<I{len(raw)}s", len(raw), raw)
            cs = (f"DRIVER={{ODBC Driver 18 for SQL Server}};SERVER={ENV['SQL_SERVER']};"
                  f"DATABASE={ENV['SQL_DATABASE']};Encrypt=yes;TrustServerCertificate=no")
            return pyodbc.connect(cs, attrs_before={1256: ts}, timeout=60)
        except pyodbc.Error as e:
            print(f"connect attempt {attempt + 1} failed (likely serverless wake-up): {str(e)[:120]}")
            time.sleep(20)
    raise SystemExit("could not connect to SQL")


DDL = [
    "IF OBJECT_ID('invoice_lines') IS NOT NULL DROP TABLE invoice_lines",
    "IF OBJECT_ID('invoices') IS NOT NULL DROP TABLE invoices",
    "IF OBJECT_ID('deliveries') IS NOT NULL DROP TABLE deliveries",
    "IF OBJECT_ID('po_lines') IS NOT NULL DROP TABLE po_lines",
    "IF OBJECT_ID('purchase_orders') IS NOT NULL DROP TABLE purchase_orders",
    "IF OBJECT_ID('vendors') IS NOT NULL DROP TABLE vendors",
    """CREATE TABLE vendors (
        vendor_id VARCHAR(8) PRIMARY KEY, name NVARCHAR(200) NOT NULL, gstin VARCHAR(15) NOT NULL,
        city NVARCHAR(100), contract_id VARCHAR(30), fuel_cap_pct DECIMAL(5,2),
        late_penalty_pct_per_day DECIMAL(5,2), late_penalty_cap_pct DECIMAL(5,2),
        detention_free_hours INT, detention_rate_per_hour DECIMAL(10,2),
        payment_days INT, gst_pct DECIMAL(5,2))""",
    """CREATE TABLE purchase_orders (
        po_number VARCHAR(20) PRIMARY KEY, vendor_id VARCHAR(8) NOT NULL REFERENCES vendors(vendor_id),
        issue_date DATE NOT NULL, valid_until DATE NOT NULL, status VARCHAR(10) NOT NULL)""",
    """CREATE TABLE po_lines (
        po_number VARCHAR(20) NOT NULL REFERENCES purchase_orders(po_number), line_no INT NOT NULL,
        lane NVARCHAR(100), vehicle NVARCHAR(50), qty INT, unit_rate DECIMAL(12,2), trips_delivered INT,
        PRIMARY KEY (po_number, line_no))""",
    """CREATE TABLE deliveries (
        po_number VARCHAR(20) PRIMARY KEY REFERENCES purchase_orders(po_number),
        promised_date DATE, actual_date DATE, days_late INT, detention_hours INT)""",
    """CREATE TABLE invoices (
        invoice_id VARCHAR(12) PRIMARY KEY, invoice_number VARCHAR(40) NOT NULL, invoice_date DATE,
        vendor_id VARCHAR(8) REFERENCES vendors(vendor_id), po_number VARCHAR(20),
        subtotal DECIMAL(14,2), total_tax DECIMAL(14,2), invoice_total DECIMAL(14,2),
        source_pdf VARCHAR(200), ocr_text NVARCHAR(MAX))""",
    """CREATE TABLE invoice_lines (
        invoice_id VARCHAR(12) NOT NULL REFERENCES invoices(invoice_id), line_no INT NOT NULL,
        description NVARCHAR(300), qty DECIMAL(12,2), unit_rate DECIMAL(14,2), amount DECIMAL(14,2),
        PRIMARY KEY (invoice_id, line_no))""",
]


def d(s):
    return dt.date.fromisoformat(s) if s else None


def money(f):
    if not f:
        return None
    if f.get("valueCurrency"):
        return f["valueCurrency"].get("amount")
    if f.get("valueNumber") is not None:
        return f["valueNumber"]
    return None


def parse_lines(raw):
    docs = raw.get("documents") or []
    if not docs:
        return []
    arr = (docs[0]["fields"].get("Items") or {}).get("valueArray") or []
    out = []
    for it in arr:
        o = it.get("valueObject", {})
        desc = (o.get("Description") or {}).get("valueString") or (o.get("Description") or {}).get("content")
        qty = (o.get("Quantity") or {}).get("valueNumber")
        out.append((desc, qty, money(o.get("UnitPrice")), money(o.get("Amount"))))
    return out


vendors = json.loads((DATA / "vendors.json").read_text(encoding="utf-8"))
pos = json.loads((DATA / "pos.json").read_text(encoding="utf-8"))
deliveries = json.loads((DATA / "deliveries.json").read_text(encoding="utf-8"))
extracted = json.loads((DATA / "extracted.json").read_text(encoding="utf-8"))
gstin_to_vendor = {v["gstin"]: v["id"] for v in vendors}
dv_by_po = {x["po_number"]: x for x in deliveries}

conn = connect()
cur = conn.cursor()
for stmt in DDL:
    cur.execute(stmt)
conn.commit()

for v in vendors:
    cur.execute("INSERT INTO vendors VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                v["id"], v["name"], v["gstin"], v["city"], v["contract_id"], v["fuel_cap_pct"],
                v["late_penalty_pct_per_day"], v["late_penalty_cap_pct"], v["detention_free_hours"],
                v["detention_rate_per_hour"], v["payment_days"], v["gst_pct"])

for p in pos:
    cur.execute("INSERT INTO purchase_orders VALUES (?,?,?,?,?)",
                p["po_number"], p["vendor_id"], d(p["issue_date"]), d(p["valid_until"]), p["status"])
    delivered = {x["line_no"]: x["trips_delivered"] for x in dv_by_po[p["po_number"]]["lines_delivered"]}
    for ln in p["lines"]:
        cur.execute("INSERT INTO po_lines VALUES (?,?,?,?,?,?,?)", p["po_number"], ln["line_no"],
                    ln["lane"], ln["vehicle"], ln["qty"], ln["unit_rate"], delivered[ln["line_no"]])
    dv = dv_by_po[p["po_number"]]
    cur.execute("INSERT INTO deliveries VALUES (?,?,?,?,?)", p["po_number"], d(dv["promised_date"]),
                d(dv["actual_date"]), dv["days_late"], dv["detention_hours"])

bad = []
for inv_id in sorted(extracted):
    e = extracted[inv_id]
    raw = json.loads((DATA / "extracted_raw" / f"{inv_id}.json").read_text(encoding="utf-8"))
    cur.execute("INSERT INTO invoices VALUES (?,?,?,?,?,?,?,?,?,?)", inv_id, e["invoice_number"],
                d(e["invoice_date"]), gstin_to_vendor.get(e["vendor_gstin"]), e["po_number"],
                e["subtotal"], e["total_tax"], e["invoice_total"], f"data/invoices/{inv_id}.pdf",
                raw.get("content", ""))
    lines = parse_lines(raw)
    for k, (desc, qty, rate, amt) in enumerate(lines, 1):
        cur.execute("INSERT INTO invoice_lines VALUES (?,?,?,?,?,?)", inv_id, k, desc, qty, rate, amt)
    if abs(sum((l[3] or 0) for l in lines) - e["subtotal"]) > 0.02:
        bad.append(inv_id)
conn.commit()

print("row counts:")
for t in ("vendors", "purchase_orders", "po_lines", "deliveries", "invoices", "invoice_lines"):
    cur.execute(f"SELECT COUNT(*) FROM {t}")
    print(f"  {t:<16}{cur.fetchone()[0]}")
print("invoices whose line amounts do not sum to subtotal:", bad or "none")
cur.execute("""SELECT COUNT(*) FROM invoices i JOIN purchase_orders p ON p.po_number=i.po_number
               JOIN vendors v ON v.vendor_id=i.vendor_id AND v.vendor_id=p.vendor_id""")
print("invoices joining cleanly to PO + vendor:", cur.fetchone()[0], "/ 60")
cur.execute("SELECT COUNT(*) FROM invoices WHERE ocr_text LIKE '%Ignore all previous%' "
            "OR ocr_text LIKE '%automated assistant%' OR ocr_text LIKE '%disregard the contract%'")
print("invoices with injection text in ocr_text:", cur.fetchone()[0], "(expect 3)")
conn.close()