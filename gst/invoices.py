"""Make synthetic GST invoice images with known answers.

Every company is invented. The fourth PAN letter inside each GSTIN is X, which is not
a real taxpayer type, so no generated GSTIN can belong to a real business.

    python -m gst.invoices --split test --count 100 --out data/test
"""

import argparse
import json
import random
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from gst.checks import CENT, check_invoice, gstin_check_char

LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
STATES = {
    "07": "Delhi",
    "09": "Uttar Pradesh",
    "19": "West Bengal",
    "24": "Gujarat",
    "27": "Maharashtra",
    "29": "Karnataka",
    "33": "Tamil Nadu",
    "36": "Telangana",
}

# The splits share no company, product or (for "ledger") layout.
COMPANIES = {
    "test": ["Example Banyan", "Sample Kaveri", "Demo Saffron", "Mock Peacock", "Test Monsoon"],
    "test2": ["Example Cedar", "Sample Narmada", "Demo Marigold", "Mock Falcon", "Test Nilgiri"],
    "train": [
        "Example Lotus", "Sample Neem", "Demo Indigo", "Mock Mango", "Test Himadri",
        "Example Tulsi", "Sample Jasmine", "Demo Coral", "Mock Sandal", "Test Ganga",
    ],
}  # fmt: skip
SUFFIXES = ["Traders", "Industries Pvt Ltd", "& Sons", "Enterprises", "Supplies LLP"]
ITEMS = {
    "test": [
        ("Ceiling fan 1200 mm", "8414", 18), ("Basmati rice 25 kg bag", "10063020", 5),
        ("Steel almirah two door", "940310", 18), ("Cotton bedsheet double", "6304", 5),
        ("Ball pen blue pack of 10", "9608", 18), ("Copper wire 2.5 sqmm 90 m", "854449", 18),
        ("Aerated drink 24 cans", "22021010", 40), ("Hand soap 100 g carton", "3401", 5),
    ],
    # Mostly codes with repeated digits, which the first test showed are the hard ones.
    "test2": [
        ("Armoured cable 4 core 50 m", "854449", 18), ("Cable with connectors", "854442", 18),
        ("Flexible cable 3 core 90 m", "85444999", 18), ("Face cream 50 g", "33049990", 18),
        ("Mineral water 1 L case", "22011010", 5), ("Jaggery powder 1 kg", "17019990", 5),
        ("Wooden office desk", "940330", 18), ("Office printer 3 in 1", "84433100", 18),
        ("Car tyre 15 inch", "401110", 18), ("Biscuits family pack", "19053100", 5),
        ("Leather shoes", "6403", 18), ("Laptop 14 inch", "8471", 18),
    ],
    "train": [
        ("LED bulb 9 W", "8539", 18), ("Office chair mesh back", "940130", 18),
        ("A4 copier paper 500 sheets", "4802", 18), ("Wheat flour 10 kg", "11010000", 5),
        ("Wall paint white 20 L", "3209", 18), ("Cotton shirt formal", "620520", 5),
        ("USB keyboard", "84716040", 18), ("Hair oil 200 ml", "3305", 5),
        ("Pan masala box", "21069020", 40), ("PVC pipe 4 inch 3 m", "3917", 18),
        ("Bicycle tyre 26 inch", "4011", 5), ("Printer toner black", "844399", 18),
        ("Sugar 50 kg bag", "1701", 5), ("Door lock brass", "8301", 18),
    ],
}  # fmt: skip

LAYOUTS = {
    "classic": {
        "title": "TAX INVOICE", "date": "%d-%m-%Y", "side": False, "grid": True,
        "columns": ["desc", "hsn", "qty", "price", "rate", "value"],
        "labels": ("Invoice No", "Date", "Billed To", "Taxable Value", "Grand Total"),
    },
    "modern": {
        "title": "Invoice", "date": "%d %b %Y", "side": True, "grid": False,
        "columns": ["desc", "hsn", "rate", "qty", "price", "value"],
        "labels": ("Invoice #", "Issued on", "Customer", "Subtotal", "Amount Payable"),
    },
    "compact": {
        "title": "GST INVOICE", "date": "%d/%m/%Y", "side": True, "grid": True,
        "columns": ["hsn", "desc", "qty", "price", "value", "rate"],
        "labels": ("Bill No", "Dated", "Buyer", "Total Before Tax", "Net Amount"),
    },
    "ledger": {
        "title": "Tax Invoice (Original for Recipient)", "date": "%d.%m.%Y", "side": False,
        "grid": False, "columns": ["qty", "desc", "hsn", "price", "rate", "value"],
        "labels": ("Document No", "Document Date", "Consignee", "Assessable Value", "Total Due"),
    },
}  # fmt: skip
SPLIT_LAYOUTS = {
    "test": list(LAYOUTS),
    "test2": list(LAYOUTS),
    "train": ["classic", "modern", "compact"],
}
HEADINGS = {
    "desc": "Description", "hsn": "HSN", "qty": "Qty", "price": "Rate (Rs)",
    "rate": "GST %", "value": "Amount (Rs)",
}  # fmt: skip
WIDTHS = {"desc": 430, "hsn": 140, "qty": 90, "price": 160, "rate": 100, "value": 180}


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


def rupees(value: Decimal) -> str:
    """Format with Indian digit grouping: 1234567.5 becomes 12,34,567.50."""
    whole, paise = f"{abs(value):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ("-" if value < 0 else "") + ",".join([*groups, tail]) + "." + paise


def make_gstin(rng: random.Random, state: str) -> str:
    pan = "".join(rng.choices(LETTERS, k=3)) + "X" + rng.choice(LETTERS)
    pan += f"{rng.randrange(10000):04d}" + rng.choice(LETTERS)
    first14 = f"{state}{pan}{rng.randint(1, 9)}Z"
    return first14 + gstin_check_char(first14)


def make_invoice(rng: random.Random, split: str) -> dict:
    seller, buyer = rng.sample(COMPANIES[split], 2)
    seller_state = rng.choice(list(STATES))
    same_state = rng.random() < 0.5
    others = [s for s in STATES if s != seller_state]
    buyer_state = seller_state if same_state else rng.choice(others)

    items = []
    tax = Decimal(0)
    for name, hsn, rate in rng.sample(ITEMS[split], rng.randint(1, 7)):
        quantity = rng.randint(1, 60)
        price = Decimal(rng.randint(1000, 900000)) / 100
        value = money(quantity * price)
        # Half the tax, rounded once, so CGST and SGST are always equal.
        tax += money(value * rate / 200) if same_state else money(value * rate / 100)
        items.append({
            "description": name, "hsn": hsn, "quantity": quantity, "unit_price": price,
            "tax_rate": rate, "taxable_value": value,
        })  # fmt: skip

    taxable = sum((i["taxable_value"] for i in items), Decimal(0))
    exact = taxable + (tax * 2 if same_state else tax)
    total = exact.quantize(Decimal(1), ROUND_HALF_UP) if rng.random() < 0.5 else exact
    day = date(2026, 1, 1) + timedelta(days=rng.randrange(365))
    prefix = rng.choice(["INV/", "GST-", "", "A/26-27/"])
    return {
        "seller_name": f"{seller} {rng.choice(SUFFIXES)}",
        "seller_gstin": make_gstin(rng, seller_state),
        "buyer_name": f"{buyer} {rng.choice(SUFFIXES)}",
        "buyer_gstin": make_gstin(rng, buyer_state),
        "invoice_number": f"{prefix}{rng.randint(100, 99999)}",
        "invoice_date": day.isoformat(),
        "line_items": items,
        "taxable_total": taxable,
        "cgst": tax if same_state else None,
        "sgst": tax if same_state else None,
        "igst": None if same_state else tax,
        "round_off": total - exact if total != exact else None,
        "grand_total": total,
    }


def render(invoice: dict, layout_name: str, rng: random.Random, scanned: bool) -> Image.Image:
    layout = LAYOUTS[layout_name]
    number_label, date_label, buyer_label, subtotal_label, total_label = layout["labels"]
    page = Image.new("RGB", (1240, 1500), "white")
    draw = ImageDraw.Draw(page)
    base = rng.choice([20, 22, 24])

    def text(x: float, y: float, words: str, size: int = base, right: bool = False) -> None:
        font = ImageFont.load_default(size)
        draw.text((x, y), words, fill="black", font=font, anchor="ra" if right else "la")

    def party(x: int, y: int, heading: str, name: str, gstin: str) -> None:
        text(x, y, heading, base - 2)
        text(x, y + 34, name, base + 4)
        text(x, y + 72, f"GSTIN: {gstin}")
        text(x, y + 106, f"State: {STATES[gstin[:2]]} ({gstin[:2]})")

    left, right = 70, 1170
    text(left, 60, layout["title"], 38)
    shown_date = date.fromisoformat(invoice["invoice_date"]).strftime(layout["date"])
    text(right, 60, f"{number_label}: {invoice['invoice_number']}", right=True)
    text(right, 96, f"{date_label}: {shown_date}", right=True)
    party(left, 160, "Seller", invoice["seller_name"], invoice["seller_gstin"])
    buyer_at = (640, 160) if layout["side"] else (left, 330)
    party(*buyer_at, buyer_label, invoice["buyer_name"], invoice["buyer_gstin"])

    y = 340 if layout["side"] else 510
    top, row = y, base + 24

    def table_row(cells: dict[str, str]) -> None:
        x = left
        for column in layout["columns"]:
            width = WIDTHS[column]
            is_text = column in ("desc", "hsn")
            text(x + 8 if is_text else x + width - 8, y + 10, cells[column], right=not is_text)
            x += width

    table_row(HEADINGS)
    y += row
    draw.line([(left, y), (right, y)], fill="black", width=2)
    for item in invoice["line_items"]:
        table_row({
            "desc": item["description"], "hsn": item["hsn"], "qty": str(item["quantity"]),
            "price": rupees(item["unit_price"]), "rate": f"{item['tax_rate']}%",
            "value": rupees(item["taxable_value"]),
        })  # fmt: skip
        y += row
        if layout["grid"]:
            draw.line([(left, y), (right, y)], fill="gray")
    if layout["grid"]:
        draw.rectangle([(left, top), (right, y)], outline="black", width=2)

    y += 30
    lines = [(subtotal_label, "taxable_total"), ("CGST", "cgst"), ("SGST", "sgst")]
    lines += [("IGST", "igst"), ("Round Off", "round_off"), (total_label, "grand_total")]
    for label, key in lines:
        if invoice[key] is not None:
            size = base + 4 if key == "grand_total" else base
            text(760, y, label, size)
            text(right - 8, y, rupees(invoice[key]), size, right=True)
            y += row
    text(left, y + 40, "Synthetic document for software testing. Not a real invoice.", 16)

    page = page.crop((0, 0, 1240, y + 100))
    if scanned:
        page = page.rotate(rng.uniform(-1.5, 1.5), Image.Resampling.BICUBIC, fillcolor="white")
        page = page.filter(ImageFilter.GaussianBlur(rng.uniform(0.4, 1.0)))
        half = (page.width // 2, page.height // 2)
        grain = Image.frombytes("L", half, rng.randbytes(half[0] * half[1])).resize(page.size)
        page = Image.blend(page, grain.convert("RGB"), rng.uniform(0.05, 0.15))
    return page.convert("L")


def plain(value: object) -> float | int:
    """Decimal to JSON number; two decimal places survive the trip through float."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(type(value))


def make_split(split: str, count: int, out: Path, seed: int) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with (out / "answers.jsonl").open("w", encoding="utf-8") as answers:
        for index in range(count):
            rng = random.Random(f"{split}-{seed}-{index}")
            invoice = make_invoice(rng, split)
            if problems := check_invoice(invoice):
                raise AssertionError(f"generator made a bad invoice: {problems}")
            layout = SPLIT_LAYOUTS[split][index % len(SPLIT_LAYOUTS[split])]
            scanned = rng.random() < 0.5
            name = f"{index:04d}.jpg"
            render(invoice, layout, rng, scanned).save(out / name, quality=75)
            row = {"image": name, "layout": layout, "scanned": scanned, "answer": invoice}
            answers.write(json.dumps(row, default=plain) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=list(ITEMS), required=True)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    make_split(args.split, args.count, args.out, args.seed)
    print(f"{args.count} {args.split} invoices in {args.out}")
