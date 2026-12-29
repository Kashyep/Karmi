# Karmi training

Tests and trains a small open model that turns Indian GST invoices into JSON.
It runs on Google Colab. The Karmi app and its deployment live in a different repository.

**This repository is public. Never add customer documents, API keys or model weights.**

## Order of work

1. [`notebooks/01_baseline.ipynb`](https://colab.research.google.com/github/Kashyep/Karmi/blob/main/notebooks/01_baseline.ipynb): test NuExtract3 as released.
2. Read the score. If it is good enough, stop.
3. [`notebooks/02_train.ipynb`](https://colab.research.google.com/github/Kashyep/Karmi/blob/main/notebooks/02_train.ipynb): train an adapter, then compare on the same test set.

Results and adapters are saved to `karmi-runs` in your Google Drive.

## What is here

| Path | Purpose |
|---|---|
| `gst/invoices.py` | Makes synthetic invoice images with known answers |
| `gst/checks.py` | GSTIN checksum, line totals, tax and grand total rules |
| `gst/score.py` | Scores one set of answers, or compares two |
| `gst/model.py` | Runs and trains NuExtract3 (needs a GPU) |
| `data/test/` | The fixed set of 100 test invoices. Never train on it |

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
