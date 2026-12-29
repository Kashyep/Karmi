# Karmi training

Tests and trains a small open model that turns Indian GST invoices into JSON.
It runs on Google Colab. The Karmi app and its deployment live in a different repository.

**This repository is public. Never add customer documents, API keys or model weights.**

## Order of work

1. [`notebooks/01_baseline.ipynb`](https://colab.research.google.com/github/Kashyep/Karmi/blob/main/notebooks/01_baseline.ipynb): test NuExtract3 as released.
2. Read the score. If it is good enough, stop.
3. [`notebooks/03_retry.ipynb`](https://colab.research.google.com/github/Kashyep/Karmi/blob/main/notebooks/03_retry.ipynb): test the date fix and the larger second read on 100 new invoices.
4. Only if the same mistakes remain, [`notebooks/02_train.ipynb`](https://colab.research.google.com/github/Kashyep/Karmi/blob/main/notebooks/02_train.ipynb): train an adapter, then compare on those 100 invoices.

Results and adapters are saved to `karmi-runs` in your Google Drive.

## Results

| Run | Test set | Fully correct | Flagged | Wrong but passed checks |
|---|---|---|---|---|
| NuExtract3 as released | `data/test` | 83 | 16 | 1 |

13 of the 17 wrong invoices had the same mistake: `854449` read as `8544449`. The one that
passed the checks had its day and month swapped. The prompt now asks for the date as printed
and `gst/checks.py` converts it, day first.

## What is here

| Path | Purpose |
|---|---|
| `gst/invoices.py` | Makes synthetic invoice images with known answers |
| `gst/checks.py` | GSTIN checksum, line totals, tax and grand total rules |
| `gst/score.py` | Scores one set of answers, or compares two |
| `gst/model.py` | Runs and trains NuExtract3 (needs a GPU) |
| `data/test/` | The first 100 test invoices. Never train on them |
| `data/test2/` | 100 different test invoices, made by notebooks 2 and 3 (not in git) |

## On your own computer

No GPU is needed for the invoices, checks and scoring:

    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt
    .venv/bin/python -m pytest

To score another model or a hosted API, write one line per invoice to a file and run
`python -m gst.score that-file.jsonl`:

    {"image": "0000.jpg", "output": "<the model's JSON answer>"}

## Limits

- The invoices are clean, one page long and use one typeface and four layouts. A good score
  here does not prove the model can read real invoices.
- The checks cannot spot a wrong name, description, date or invoice number that looks plausible.
- `python -m gst.model run` appends to its output file. Use a new file for a new model.

NuExtract3 is published by NuMind under the Apache 2.0 licence.
