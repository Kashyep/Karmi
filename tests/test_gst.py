import copy
import json
import random

import pytest

from gst.checks import check_invoice, gstin_check_char, gstin_ok
from gst.invoices import COMPANIES, ITEMS, SPLIT_LAYOUTS, make_invoice, make_split, plain, rupees
from gst.score import chance_of_luck, evaluate, parse, wrong_fields


def sample(split="test", seed=0):
    return json.loads(json.dumps(make_invoice(random.Random(seed), split), default=plain))


@pytest.mark.parametrize("split", ["test", "train"])
def test_generated_invoices_pass_after_json_round_trip(split):
    for seed in range(500):
        assert check_invoice(sample(split, seed)) == []


def test_generated_gstins_cannot_be_real():
    for seed in range(200):
        assert sample(seed=seed)["seller_gstin"][5] == "X"


def test_checksum_catches_every_single_character_misread():
    good = sample()["seller_gstin"]
    assert gstin_ok(good)
    for position in range(14):
        for char in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            if char != good[position]:
                misread = good[:position] + char + good[position + 1 : 14]
                assert gstin_check_char(misread) != good[14]


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda i: i.update(grand_total=i["grand_total"] + 1), "do not add up to grand_total"),
        (lambda i: i.update(taxable_total=i["taxable_total"] + 1), "add up to taxable_total"),
        (lambda i: i["line_items"][0].update(quantity=61), "quantity x price"),
        (lambda i: i["line_items"][0].update(tax_rate=99), "line tax rates"),
        (lambda i: i["line_items"][0].update(hsn="12"), "HSN"),
        (lambda i: i["line_items"][0].update(unit_price="abc"), "unreadable number"),
        (lambda i: i["line_items"].clear(), "line_items is empty"),
        (lambda i: i.update(invoice_date="2026-02-30"), "invoice_date"),
        (lambda i: i.update(buyer_gstin=i["seller_gstin"]), "same GSTIN"),
        (lambda i: i.update(seller_name=None), "seller_name is missing"),
        (lambda i: i.update(cgst="NaN"), "cgst is not a number"),
    ],
)
def test_checks_catch_errors(change, problem):
    invoice = sample()
    change(invoice)
    assert any(problem in p for p in check_invoice(invoice))


@pytest.mark.parametrize("junk", [None, [], "x", {}, {"line_items": [None]}, {"line_items": 3}])
def test_checks_survive_junk(junk):
    assert check_invoice(junk)
    assert wrong_fields(junk, sample())


def test_scoring_ignores_formatting_but_not_values():
    want = sample()
    got = copy.deepcopy(want)
    got["seller_name"] = got["seller_name"].upper()
    got["grand_total"] = str(got["grand_total"])
    got["igst"], got["cgst"], got["sgst"] = (got[k] or 0 for k in ("igst", "cgst", "sgst"))
    assert wrong_fields(got, want) == []
    got["invoice_number"] += "1"
    got["line_items"][0]["hsn"] = "0000"
    assert wrong_fields(got, want) == ["invoice_number", "line hsn"]


def test_parse():
    assert parse('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse('Here you go: {"a": 1}') is None


def test_missing_prediction_counts_as_wrong(tmp_path):
    make_split("test", 2, tmp_path, seed=5)
    answers = tmp_path / "answers.jsonl"
    first = json.loads(answers.read_text().splitlines()[0])
    predictions = tmp_path / "p.jsonl"
    row = {"image": first["image"], "output": json.dumps(first["answer"])}
    predictions.write_text(json.dumps(row) + "\n")
    result = evaluate(predictions, answers)
    assert result["0000.jpg"] == ([], [])
    assert result["0001.jpg"][0] == ["invalid JSON"]


def test_train_and_test_do_not_overlap():
    assert not set(COMPANIES["test"]) & set(COMPANIES["train"])
    assert not {i[0] for i in ITEMS["test"]} & {i[0] for i in ITEMS["train"]}
    assert "ledger" not in SPLIT_LAYOUTS["train"]


def test_small_helpers():
    assert rupees(12345675 / 10) == "12,34,567.50"
    assert chance_of_luck(0, 0) == 1.0
    assert chance_of_luck(10, 0) == pytest.approx(2 / 1024)
