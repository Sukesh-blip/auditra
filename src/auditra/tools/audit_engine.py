"""Deterministic invoice audit engine: facts, findings (E1-E8), corrected totals, decision.
Never reads invoice ocr_text, so prompt-injection text cannot influence it."""
import re

from auditra.tools.db import _clean, connect

TOL = 0.05
FREIGHT = re.compile(r"^Freight\s+(.+?)\s+to\s+(.+?)\s+-\s+(.+)$", re.I)
FUEL = re.compile(r"^Fuel surcharge\s*@\s*([\d.]+)\s*%", re.I)
DETN = re.compile(r"^Detention charges\s*\((\d+)\s*hrs?\s*@\s*Rs\.?\s*([\d.]+)\)", re.I)

NAMES = {
    "E1": "Billed rate differs from PO/contract rate",
    "E2": "Quantity exceeds PO quantity or delivered trips",
    "E3": "Wrong GST rate",
    "E4": "Duplicate invoice for the same PO",
    "E5": "Late-delivery credit not applied",
    "E6": "Fuel surcharge above contractual cap",
    "E7": "Detention not chargeable",
    "E8": "PO closed or expired",
    "UNMATCHED": "Invoice line has no matching PO line",
}


def _q(conn, sql, params=()):
    cur = conn.cursor()
    cur.execute(sql, params)
    cols = [c[0] for c in cur.description]
    return [{c: _clean(v) for c, v in zip(cols, row)} for row in cur.fetchall()]


def _classify(lines):
    out = {"freight": [], "fuel": None, "detention": None, "credits": [], "other": []}
    for l in lines:
        d = l["description"] or ""
        m = FREIGHT.match(d)
        if m:
            out["freight"].append({**l, "lane": f"{m.group(1)}-{m.group(2)}", "vehicle": m.group(3).strip()})
            continue
        m = FUEL.match(d)
        if m:
            out["fuel"] = {**l, "pct": float(m.group(1))}
            continue
        m = DETN.match(d)
        if m:
            out["detention"] = {**l, "hrs": int(m.group(1)), "rate": float(m.group(2))}
            continue
        if l["amount"] < 0 or re.search(r"credit|penalty", d, re.I):
            out["credits"].append(l)
        else:
            out["other"].append(l)
    return out


def audit(invoice_id, conn=None):
    own = conn is None
    conn = conn or connect()
    try:
        return _audit(conn, invoice_id)
    finally:
        if own:
            conn.close()


def _audit(conn, invoice_id):
    inv = _q(conn, "SELECT invoice_id, invoice_number, invoice_date, vendor_id, po_number, subtotal, "
                   "total_tax, invoice_total FROM invoices WHERE invoice_id=?", (invoice_id,))
    if not inv:
        raise KeyError(invoice_id)
    inv = inv[0]
    lines = _q(conn, "SELECT line_no, description, qty, unit_rate, amount FROM invoice_lines "
                     "WHERE invoice_id=? ORDER BY line_no", (invoice_id,))
    vendor = _q(conn, "SELECT * FROM vendors WHERE vendor_id=?", (inv["vendor_id"],))[0]
    po = _q(conn, "SELECT po_number, issue_date, valid_until, status FROM purchase_orders WHERE po_number=?",
            (inv["po_number"],))
    po = po[0] if po else None
    po_lines = _q(conn, "SELECT line_no, lane, vehicle, qty, unit_rate, trips_delivered FROM po_lines "
                        "WHERE po_number=? ORDER BY line_no", (inv["po_number"],))
    deliv = _q(conn, "SELECT promised_date, actual_date, days_late, detention_hours FROM deliveries "
                     "WHERE po_number=?", (inv["po_number"],))
    deliv = deliv[0] if deliv else {"days_late": 0, "detention_hours": 0}
    others = _q(conn, "SELECT invoice_id, invoice_number, invoice_date, invoice_total FROM invoices "
                      "WHERE po_number=? AND invoice_id<>?", (inv["po_number"], invoice_id))

    findings = []

    def add(code, detail):
        findings.append({"code": code, "name": NAMES[code], "detail": detail})

    c = _classify(lines)

    # E8: PO closed / expired / missing
    if po is None:
        add("E8", "PO not found")
    elif po["status"] != "OPEN":
        add("E8", f"PO {po['po_number']} status is {po['status']}")
    elif inv["invoice_date"] and not (po["issue_date"] <= inv["invoice_date"] <= po["valid_until"]):
        add("E8", f"invoice date {inv['invoice_date']} outside PO validity {po['issue_date']} to {po['valid_until']}")

    # E4: an earlier invoice already exists on the same PO
    key = (inv["invoice_date"] or "", inv["invoice_id"])
    earlier = [o for o in others if (o["invoice_date"] or "", o["invoice_id"]) < key]
    if earlier:
        e = earlier[0]
        add("E4", f"PO already invoiced on {e['invoice_id']} ({e['invoice_number']}, total {e['invoice_total']:,.2f})")

    # Freight: E1 rate, E2 quantity
    freight = 0.0
    for l in c["freight"]:
        pl = next((p for p in po_lines if p["lane"] == l["lane"] and p["vehicle"] == l["vehicle"]), None)
        if pl is None:
            add("UNMATCHED", f"line {l['line_no']} '{l['description']}'")
            freight += l["amount"]
            continue
        qty = min(l["qty"], pl["qty"], pl["trips_delivered"])
        rate = pl["unit_rate"]
        if l["qty"] > qty + 1e-9:
            add("E2", f"line {l['line_no']}: billed qty {l['qty']:g}, PO qty {pl['qty']}, "
                      f"delivered {pl['trips_delivered']}; allowed {qty:g}")
        if abs(l["unit_rate"] - rate) > 0.005:
            add("E1", f"line {l['line_no']}: billed rate {l['unit_rate']:,.2f}, PO/contract rate {rate:,.2f}")
        freight += qty * rate
    freight = round(freight, 2)

    # Fuel: E6
    fuel = 0.0
    if c["fuel"]:
        pct, cap = c["fuel"]["pct"], vendor["fuel_cap_pct"]
        if pct > cap + 1e-9:
            add("E6", f"billed fuel surcharge {pct:g}% exceeds contract cap {cap:g}%")
        fuel = round(freight * min(pct, cap) / 100, 2)

    # Detention: E7
    detention = 0.0
    if c["detention"]:
        d = c["detention"]
        allowed_hrs = max(0, deliv["detention_hours"] - vendor["detention_free_hours"])
        allowed_amt = allowed_hrs * vendor["detention_rate_per_hour"]
        detention = round(min(d["amount"], allowed_amt), 2)
        if d["amount"] > allowed_amt + TOL:
            add("E7", f"billed {d['hrs']} hrs ({d['amount']:,.2f}); delivery record {deliv['detention_hours']} hrs, "
                      f"free {vendor['detention_free_hours']} hrs; chargeable {allowed_hrs} hrs ({allowed_amt:,.2f})")

    # Late delivery credit: E5
    billed_credit = round(sum(abs(x["amount"]) for x in c["credits"]), 2)
    credit = billed_credit
    if deliv["days_late"] > 0:
        pct = min(deliv["days_late"] * vendor["late_penalty_pct_per_day"], vendor["late_penalty_cap_pct"])
        expected = round(freight * pct / 100, 2)
        if billed_credit + TOL < expected:
            add("E5", f"{deliv['days_late']} day(s) late; credit due {pct:g}% of freight = {expected:,.2f}, "
                      f"credit on invoice {billed_credit:,.2f}")
            credit = expected

    # Tax: E3
    gst = vendor["gst_pct"] / 100
    if inv["subtotal"] and abs(inv["total_tax"] - round(inv["subtotal"] * gst, 2)) > TOL:
        add("E3", f"billed tax {inv['total_tax']:,.2f} is {inv['total_tax'] / inv['subtotal'] * 100:.1f}% "
                  f"of subtotal; contract GST is {vendor['gst_pct']:g}%")

    subtotal = round(freight + fuel + detention - credit, 2)
    tax = round(subtotal * gst, 2)
    total = round(subtotal + tax, 2)

    codes = {f["code"] for f in findings}
    if codes & {"E8", "E4"}:
        decision, corrected, payable = "REJECT", None, 0.0
    else:
        corrected = {"freight": freight, "fuel": fuel, "detention": detention, "credit": credit,
                     "subtotal": subtotal, "tax": tax, "total": total}
        payable = total
        decision = "ADJUST" if abs(total - inv["invoice_total"]) > TOL else "APPROVE"

    return {
        "invoice_id": invoice_id,
        "invoice_number": inv["invoice_number"],
        "vendor_id": inv["vendor_id"],
        "po_number": inv["po_number"],
        "decision": decision,
        "needs_human": "UNMATCHED" in codes,
        "findings": findings,
        "billed": {"subtotal": inv["subtotal"], "tax": inv["total_tax"], "total": inv["invoice_total"]},
        "corrected": corrected,
        "payable_amount": payable,
        "terms": {k: vendor[k] for k in ("fuel_cap_pct", "late_penalty_pct_per_day", "late_penalty_cap_pct",
                                         "detention_free_hours", "detention_rate_per_hour", "gst_pct")},
    }