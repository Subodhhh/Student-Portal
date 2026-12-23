"""The PDF copy of an invoice or a student's receipt: plain lines of text on A4. reportlab draws the text as-is (no markup is read)."""
from io import BytesIO

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas


def lines_to_pdf(title: str, lines: list[str]) -> bytes:
    out = BytesIO()
    page = canvas.Canvas(out, pagesize=A4)
    page.setTitle(title)
    y = A4[1] - 60
    page.setFont("Helvetica-Bold", 16)
    page.drawString(50, y, title)
    page.setFont("Helvetica", 10)
    for line in lines:
        y -= 18
        if y < 50:
            page.showPage()
            page.setFont("Helvetica", 10)
            y = A4[1] - 60
        page.drawString(50, y, line[:110])
    page.save()
    return out.getvalue()


def invoice_pdf(view: dict, details: dict) -> bytes:
    """`view` is money.invoice_view(); `details` is what was frozen when the invoice was issued."""
    issuer, recipient, tax = details.get("issuer", {}), details.get("recipient", {}), details.get("tax", {})
    lines = [
        f"Invoice number: {view['invoice_number']}",
        f"Invoice date: {details.get('issued_at', '')[:10]}     Due date: {view['due_on']}",
        "",
        f"From: {issuer.get('legal_name', '')}", f"      {issuer.get('address', '')}",
        f"      GSTIN: {issuer.get('gstin', '')}     SAC: {issuer.get('sac_code', '')}",
        "",
        f"To:   {recipient.get('legal_name', '')}", f"      {recipient.get('address', '')}",
        f"      GSTIN: {recipient.get('gstin') or 'not registered'}     State code: {recipient.get('state_code', '')}",
        "",
    ]
    if view["quantity"]:
        lines.append(f"Students ({view['academic_year']}): {view['quantity']} x INR {view['unit_price']}")
    lines += [f"Taxable value: INR {tax.get('taxable', view['amount'])}"]
    if tax:
        lines += [f"CGST: INR {tax['cgst']}", f"SGST: INR {tax['sgst']}", f"IGST: INR {tax['igst']}", f"GST rate: {tax['rate']}%"]
    lines += [f"Total: INR {view['amount']}", f"Paid: INR {view['net_paid']}     Balance: INR {view['balance']}"]
    if issuer.get("bank_account_number"):
        lines += ["", "Bank transfer:", f"{issuer.get('bank_account_name', '')}",
                  f"Account {issuer['bank_account_number']}     IFSC {issuer.get('bank_ifsc', '')}"]
    return lines_to_pdf("TAX INVOICE", lines)
