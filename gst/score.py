"""Score predictions against the answer key, or compare two sets of predictions.

    python -m gst.score runs/base.jsonl
    python -m gst.score runs/base.jsonl runs/tuned.jsonl

A predictions file has one {"image": ..., "output": "<raw model text>"} per line, so
results from any model or hosted API can be scored the same way.
"""

import argparse
import json
from collections import Counter
from math import comb
from pathlib import Path

from gst.checks import check_invoice, iso_date, number

NUMBERS = {
    "taxable_total", "cgst", "sgst", "igst", "round_off", "grand_total",
    "quantity", "unit_price", "tax_rate", "taxable_value",
}  # fmt: skip
ZERO_IF_ABSENT = {"cgst", "sgst", "igst", "round_off"}


def parse(output: str) -> object:
    """Read the model's JSON, allowing only a surrounding ``` fence. None if invalid."""
    body = output.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return None


def read_answer(output: str) -> object:
    """The model's answer with its printed date converted. Use this, not parse(), for checks."""
    answer = parse(output)
    if isinstance(answer, dict) and answer.get("invoice_date"):
        answer["invoice_date"] = iso_date(answer["invoice_date"])
    return answer


def same(name: str, got: object, want: object) -> bool:
    if name in NUMBERS:
        left, right = number(got), number(want)
        if name in ZERO_IF_ABSENT:
            left = 0 if got in (None, "") else left
            right = 0 if want is None else right
        return left is not None and left == right
    return " ".join(str(got).split()).casefold() == " ".join(str(want).split()).casefold()


def wrong_fields(got: object, want: dict) -> list[str]:
    """Names of fields that differ. Lines are compared in order."""
    if not isinstance(got, dict):
        return ["invalid JSON"]
    wrong = [k for k in want if k != "line_items" and not same(k, got.get(k), want[k])]
    lines = got.get("line_items")
    lines = lines if isinstance(lines, list) else []
    if len(lines) != len(want["line_items"]):
        return [*wrong, "number of lines"]
    for line, truth in zip(lines, want["line_items"], strict=True):
        line = line if isinstance(line, dict) else {}
        wrong += [f"line {k}" for k in truth if not same(k, line.get(k), truth[k])]
    return wrong


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def evaluate(
    predictions: Path, answers: Path, key: str = "output"
) -> dict[str, tuple[list[str], list[str]]]:
    """Map each image to (wrong fields, broken rules). A missing prediction counts as wrong."""
    outputs = {row["image"]: row.get(key, row["output"]) for row in read_jsonl(predictions)}
    result = {}
    for row in read_jsonl(answers):
        got = read_answer(outputs.get(row["image"], ""))
        result[row["image"]] = (wrong_fields(got, row["answer"]), check_invoice(got))
    return result


def report(name: str, result: dict[str, tuple[list[str], list[str]]], answers: Path) -> None:
    total = len(result)
    correct = sum(not wrong for wrong, _ in result.values())
    flagged = sum(bool(broken) for _, broken in result.values())
    missed = [image for image, (wrong, broken) in result.items() if wrong and not broken]
    print(f"\n{name}: {total} invoices")
    print(f"  fully correct              {correct}")
    print(f"  flagged for retry          {flagged}")
    print(f"  wrong but passed checks    {len(missed)}  {missed[:10]}")
    for key in ("layout", "scanned"):
        groups: dict[str, list[bool]] = {}
        for row in read_jsonl(answers):
            groups.setdefault(str(row[key]), []).append(not result[row["image"]][0])
        parts = [f"{group} {sum(oks)}/{len(oks)}" for group, oks in sorted(groups.items())]
        print(f"  correct by {key}: " + ", ".join(parts))
    mistakes = Counter(field for wrong, _ in result.values() for field in set(wrong))
    print("  most common mistakes: " + str(mistakes.most_common(8)))


def report_retry(predictions: Path, answers: Path) -> None:
    """Show what the second, larger read changed. Prints nothing if there was none."""
    retried = [row["image"] for row in read_jsonl(predictions) if "first_output" in row]
    if not retried:
        return
    final = evaluate(predictions, answers)
    first = evaluate(predictions, answers, "first_output")
    accepted = [image for image in retried if not final[image][1]]
    wrong = [image for image in accepted if final[image][0]]
    print(f"  correct on the first read  {sum(not w for w, _ in first.values())}")
    print(f"  read a second time         {len(retried)}")
    print(f"  second read accepted       {len(accepted)}, of which wrong: {len(wrong)}  {wrong}")


def print_mistakes(predictions: Path, answers: Path) -> None:
    """List what the model wrote beside the right answer."""
    outputs = {row["image"]: row["output"] for row in read_jsonl(predictions)}
    for row in read_jsonl(answers):
        got, want = read_answer(outputs.get(row["image"], "")), row["answer"]
        if not (wrong := wrong_fields(got, want)):
            continue
        print(row["image"], row["layout"], "scanned" if row["scanned"] else "clean", wrong)
        if not isinstance(got, dict):
            continue
        for k in want:
            if k != "line_items" and not same(k, got.get(k), want[k]):
                print(f"    {k} | got {got.get(k)!r} | want {want[k]!r}")
        if "number of lines" in wrong:
            continue
        for line, truth in zip(got.get("line_items") or [], want["line_items"], strict=False):
            line = line if isinstance(line, dict) else {}
            for k in truth:
                if not same(k, line.get(k), truth[k]):
                    name = truth["description"]
                    print(f"    {name}: {k} | got {line.get(k)!r} | want {truth[k]!r}")


def chance_of_luck(better: int, worse: int) -> float:
    """Two-sided exact sign test on the invoices where the two models disagree."""
    n = better + worse
    tail = sum(comb(n, k) for k in range(min(better, worse) + 1))
    return min(1.0, 2 * tail / 2**n)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("predictions", type=Path)
    parser.add_argument("challenger", type=Path, nargs="?")
    parser.add_argument("--answers", type=Path, default=Path("data/test/answers.jsonl"))
    parser.add_argument("--mistakes", action="store_true", help="list every wrong field")
    args = parser.parse_args()
    base = evaluate(args.predictions, args.answers)
    report(args.predictions.stem, base, args.answers)
    report_retry(args.predictions, args.answers)
    if args.mistakes:
        print_mistakes(args.predictions, args.answers)
    if args.challenger:
        new = evaluate(args.challenger, args.answers)
        report(args.challenger.stem, new, args.answers)
        report_retry(args.challenger, args.answers)
        better = sum(bool(base[i][0]) and not new[i][0] for i in base)
        worse = sum(not base[i][0] and bool(new[i][0]) for i in base)
        luck = chance_of_luck(better, worse)
        print(f"\nFixed {better}, broke {worse}. Probability of a gap this big by luck: {luck:.3f}")
        print("Clear win." if better > worse and luck < 0.05 else "Not a clear win.")
