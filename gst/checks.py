"""Rules a correct GST invoice must satisfy. No model and no answer key needed.

These catch wrong numbers and misread GSTINs. They cannot catch a wrong name,
description, date or invoice number that is still plausible.
"""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN = re.compile(r"\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]")
CENT = Decimal("0.01")
# Indian invoices print the day first, so month-first is never tried.
DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d/%m/%y",
    "%d/%b/%Y",
    "%d/%b/%y",
    "%d/%B/%Y",
    "%d/%B/%y",
)

REQUIRED = (
    "seller_name",
    "seller_gstin",
    "buyer_name",
    "buyer_gstin",
    "invoice_number",
    "invoice_date",
    "taxable_total",
    "grand_total",
)


def gstin_check_char(first14: str) -> str:
    """Return the 15th character of a GSTIN (base-36 weighted checksum)."""
    total = 0
    for i, char in enumerate(first14):
        product = ALPHABET.index(char) * (1 + i % 2)
        total += product // 36 + product % 36
    return ALPHABET[-total % 36]


def gstin_ok(value: object) -> bool:
    return (
        isinstance(value, str)
        and GSTIN.fullmatch(value) is not None
        and gstin_check_char(value[:14]) == value[14]
    )


def iso_date(printed: object) -> object:
    """Turn a printed date into YYYY-MM-DD. An unreadable one is returned unchanged."""
    text = str(printed).strip()
    # 03-01-2026, 03.01.2026 and 03 Jan 2026 all become the 03/01/2026 style.
    slashed = re.sub(r"[-./,\s]+", "/", text)
    for pattern in DATE_FORMATS:
        try:
            day = datetime.strptime(text if pattern[1] == "Y" else slashed, pattern)
            return day.date().isoformat()
        except ValueError:
            continue
    return printed


def number(value: object) -> Decimal | None:
    """Read a JSON value as a finite Decimal, or None if it is not a number."""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def check_invoice(invoice: object) -> list[str]:
    """Return every rule the invoice breaks. An empty list means it passed."""
    if not isinstance(invoice, dict):
        return ["output is not a JSON object"]

    problems = [f"{name} is missing" for name in REQUIRED if invoice.get(name) in (None, "")]

    for name in ("seller_gstin", "buyer_gstin"):
        if invoice.get(name) and not gstin_ok(invoice[name]):
            problems.append(f"{name} fails its checksum")
    if invoice.get("seller_gstin") and invoice.get("seller_gstin") == invoice.get("buyer_gstin"):
        problems.append("seller and buyer have the same GSTIN")

    if invoice.get("invoice_date"):
        try:
            date.fromisoformat(str(invoice["invoice_date"]))
        except ValueError:
            problems.append("invoice_date is not a real YYYY-MM-DD date")
    if len(str(invoice.get("invoice_number") or "")) > 16:
        problems.append("invoice_number is longer than 16 characters")

    items = invoice.get("line_items")
    if not isinstance(items, list) or not items:
        return [*problems, "line_items is empty"]

    line_sum = tax_sum = Decimal(0)
    readable = True
    for position, item in enumerate(items, 1):
        fields = item if isinstance(item, dict) else {}
        values = [
            number(fields.get(k)) for k in ("quantity", "unit_price", "tax_rate", "taxable_value")
        ]
        if any(v is None for v in values):
            problems.append(f"line {position} has a missing or unreadable number")
            readable = False
            continue
        quantity, price, rate, value = (v for v in values if v is not None)
        if abs(quantity * price - value) > CENT:
            problems.append(f"line {position}: quantity x price does not equal its value")
        if not re.fullmatch(r"\d{4}|\d{6}|\d{8}", str(fields.get("hsn") or "")):
            problems.append(f"line {position}: HSN code is not 4, 6 or 8 digits")
        line_sum += value
        tax_sum += value * rate / 100

    amounts: dict[str, Decimal] = {}
    for name in ("taxable_total", "cgst", "sgst", "igst", "round_off", "grand_total"):
        parsed = number(invoice.get(name))
        if parsed is None and invoice.get(name) not in (None, ""):
            problems.append(f"{name} is not a number")
            readable = False
        amounts[name] = parsed if parsed is not None else Decimal(0)

    taxes = amounts["cgst"] + amounts["sgst"] + amounts["igst"]
    if readable:
        if abs(line_sum - amounts["taxable_total"]) > CENT:
            problems.append("line values do not add up to taxable_total")
        # Each line may round each half of its tax, so allow one paisa per line plus one.
        if abs(tax_sum - taxes) > CENT * (len(items) + 1):
            problems.append("tax does not match the line tax rates")
    if amounts["cgst"] != amounts["sgst"]:
        problems.append("cgst and sgst differ")
    if amounts["igst"] and (amounts["cgst"] or amounts["sgst"]):
        problems.append("igst appears together with cgst or sgst")
    if abs(amounts["round_off"]) >= 1:
        problems.append("round_off is one rupee or more")
    if amounts["taxable_total"] + taxes + amounts["round_off"] != amounts["grand_total"]:
        problems.append("total, tax and round_off do not add up to grand_total")
    return problems
