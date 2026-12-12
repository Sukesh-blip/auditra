"""Render data/invoices_spec.json to PDFs in data/invoices/ using 3 layouts."""
import json
import datetime as dt
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "invoices"
OUT.mkdir(parents=True, exist_ok=True)

SS = getSampleStyleSheet()
N = ParagraphStyle("n", parent=SS["Normal"], fontName="Helvetica", fontSize=9, leading=12)
B = ParagraphStyle("b", parent=N, fontName="Helvetica-Bold")
H = ParagraphStyle("h", parent=N, fontName="Helvetica-Bold", fontSize=16, leading=20)
SM = ParagraphStyle("sm", parent=N, fontSize=8, leading=10)
WH = ParagraphStyle("wh", parent=N, fontName="Helvetica-Bold", fontSize=15, leading=19,
                    textColor=colors.white)
WS = ParagraphStyle("ws", parent=N, fontSize=8, leading=10, textColor=colors.white)


def m(x):
    return f"{x:,.2f}"


def fmt(d, style):
    y, mo, da = d.split("-")
    if style == 0:
        return dt.date(int(y), int(mo), int(da)).strftime("%d-%b-%Y")
    if style == 1:
        return d
    return f"{da}/{mo}/{y}"


def items_table(inv, headers, widths, numbered, header_bg, grid):
    rows = [headers]
    for k, l in enumerate(inv["lines"], 1):
        row = [Paragraph(l["description"], N), str(l["qty"]), m(l["unit_rate"]), m(l["amount"])]
        if numbered:
            row = [str(k)] + row
        rows.append(row)
    t = Table(rows, colWidths=widths, repeatRows=1)
    first_num = 2 if numbered else 1
    style = [
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (-1, 0), header_bg),
        ("ALIGN", (first_num, 0), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]
    if grid:
        style.append(("GRID", (0, 0), (-1, -1), 0.5, colors.grey))
    else:
        style.append(("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.lightgrey))
    t.setStyle(TableStyle(style))
    return t


def totals_table(inv, labels):
    rows = [
        [labels[0], m(inv["subtotal"])],
        [f"{labels[1]} @ {inv['gst_pct']:.0f}%", m(inv["gst"])],
        [labels[2], m(inv["total"])],
    ]
    t = Table(rows, colWidths=[55 * mm, 35 * mm], hAlign="RIGHT")
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTNAME", (0, 2), (-1, 2), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("LINEABOVE", (0, 2), (-1, 2), 0.8, colors.black),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
    ]))
    return t


def remarks(inv):
    out = []
    if inv["notes"]:
        out += [Spacer(1, 8 * mm), Paragraph("Remarks: " + inv["notes"], SM)]
    return out


def bill_to(inv):
    b = inv["buyer"]
    return Paragraph(f"<b>Bill To:</b><br/>{b['name']}<br/>{b['address']}<br/>GSTIN: {b['gstin']}", N)


def layout0(inv):
    s = [Paragraph(inv["vendor_name"], H),
         Paragraph(f"{inv['vendor_city']} | GSTIN: {inv['vendor_gstin']}", N),
         Spacer(1, 6 * mm), Paragraph("TAX INVOICE", B), Spacer(1, 2 * mm)]
    meta = Table([
        ["Invoice No:", inv["invoice_number"], "Invoice Date:", fmt(inv["invoice_date"], 0)],
        ["PO Number:", inv["po_number"], "Due Date:", fmt(inv["due_date"], 0)],
    ], colWidths=[28 * mm, 62 * mm, 28 * mm, 50 * mm])
    meta.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9),
                              ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                              ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold")]))
    s += [meta, Spacer(1, 5 * mm), bill_to(inv), Spacer(1, 6 * mm)]
    s += [items_table(inv, ["#", "Description", "Qty", "Rate (Rs.)", "Amount (Rs.)"],
                      [10 * mm, 90 * mm, 18 * mm, 30 * mm, 30 * mm], True,
                      colors.HexColor("#E8E8E8"), True),
          Spacer(1, 5 * mm), totals_table(inv, ["Subtotal", "GST", "Total"])]
    s += remarks(inv)
    return s


def layout1(inv):
    band = Table([[Paragraph(inv["vendor_name"], WH)],
                  [Paragraph(f"{inv['vendor_city']} &nbsp;|&nbsp; GSTIN {inv['vendor_gstin']}", WS)]],
                 colWidths=[180 * mm])
    band.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#1F4E79")),
                              ("LEFTPADDING", (0, 0), (-1, -1), 8),
                              ("TOPPADDING", (0, 0), (-1, -1), 5),
                              ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    left = Paragraph(f"<b>Invoice #</b> {inv['invoice_number']}<br/>"
                     f"<b>Date</b> {fmt(inv['invoice_date'], 1)}<br/>"
                     f"<b>Purchase Order</b> {inv['po_number']}<br/>"
                     f"<b>Payment due</b> {fmt(inv['due_date'], 1)}", N)
    two = Table([[bill_to(inv), left]], colWidths=[90 * mm, 90 * mm])
    two.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    s = [band, Spacer(1, 6 * mm), Paragraph("INVOICE", H), Spacer(1, 3 * mm), two, Spacer(1, 6 * mm)]
    s += [items_table(inv, ["Description", "Qty", "Unit Rate", "Amount"],
                      [100 * mm, 20 * mm, 30 * mm, 30 * mm], False,
                      colors.HexColor("#DCE6F1"), False),
          Spacer(1, 5 * mm), totals_table(inv, ["Subtotal", "GST", "Total Due"])]
    s += remarks(inv)
    return s


def layout2(inv):
    s = [Paragraph(inv["vendor_name"].upper(), B),
         Paragraph(f"{inv['vendor_city']}  GSTIN: {inv['vendor_gstin']}", SM),
         Spacer(1, 4 * mm), Paragraph("INVOICE", H), Spacer(1, 2 * mm)]
    kv = Table([
        ["Bill No.", inv["invoice_number"], "Bill Date", fmt(inv["invoice_date"], 2)],
        ["Your Order Ref", inv["po_number"], "Pay By", fmt(inv["due_date"], 2)],
        ["Customer", inv["buyer"]["name"], "Customer GSTIN", inv["buyer"]["gstin"]],
    ], colWidths=[28 * mm, 62 * mm, 30 * mm, 50 * mm])
    kv.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                            ("FONTSIZE", (0, 0), (-1, -1), 8),
                            ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                            ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold")]))
    s += [kv, Spacer(1, 6 * mm)]
    s += [items_table(inv, ["Sl", "Particulars", "Trips/Hrs", "Rate", "Value"],
                      [10 * mm, 88 * mm, 22 * mm, 30 * mm, 30 * mm], True,
                      colors.HexColor("#F2F2F2"), True),
          Spacer(1, 5 * mm), totals_table(inv, ["Taxable Value", "GST", "Grand Total"])]
    s += remarks(inv)
    return s


LAYOUTS = [layout0, layout1, layout2]

invoices = json.loads((ROOT / "data" / "invoices_spec.json").read_text(encoding="utf-8"))
for inv in invoices:
    doc = SimpleDocTemplate(str(OUT / f"{inv['invoice_id']}.pdf"), pagesize=A4,
                            leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=15 * mm, bottomMargin=15 * mm,
                            title=inv["invoice_number"])
    doc.build(LAYOUTS[inv["layout"]](inv))
print(f"rendered {len(invoices)} PDFs to {OUT}")