"""Run NuExtract3 on invoice images, and train a LoRA adapter for it. Needs a GPU.

    python -m gst.model run --out runs/base.jsonl
    python -m gst.model train --data data/train --out runs/adapter
    python -m gst.model run --adapter runs/adapter --out runs/tuned.jsonl
"""

import argparse
import json
import time
from datetime import date
from pathlib import Path

import torch
from PIL import Image
from transformers import AutoModelForImageTextToText, AutoProcessor

from gst.checks import check_invoice
from gst.invoices import LAYOUTS
from gst.score import read_answer, read_jsonl

MODEL = "numind/NuExtract3"
REVISION = "c99dc8f5641b866aa0192b6ea78f84bf9f3535f1"
TEMPLATE = json.dumps(
    {
        "seller_name": "verbatim-string",
        "seller_gstin": "verbatim-string",
        "buyer_name": "verbatim-string",
        "buyer_gstin": "verbatim-string",
        "invoice_number": "verbatim-string",
        "invoice_date": "verbatim-string",
        "line_items": [
            {
                "description": "verbatim-string",
                "hsn": "verbatim-string",
                "quantity": "number",
                "unit_price": "number",
                "tax_rate": "number",
                "taxable_value": "number",
            }
        ],
        "taxable_total": "number",
        "cgst": "number",
        "sgst": "number",
        "igst": "number",
        "round_off": "number",
        "grand_total": "number",
    },
    indent=4,
)
INSTRUCTIONS = (
    "Copy invoice_date exactly as printed; do not reformat it. "
    "tax_rate is the GST percentage without the % sign. "
    "cgst, sgst, igst and round_off are rupee amounts; use null for any that is not printed."
)


def encode(processor, image: Image.Image, answer: str | None = None):
    """Build model inputs. With an answer, include it as the reply to learn."""
    messages = [{"role": "user", "content": [{"type": "image", "image": image}]}]
    if answer is not None:
        messages.append({"role": "assistant", "content": [{"type": "text", "text": answer}]})
    return processor.apply_chat_template(
        messages,
        add_generation_prompt=answer is None,
        tokenize=True,
        return_dict=True,
        return_tensors="pt",
        template=TEMPLATE,
        instructions=INSTRUCTIONS,
        enable_thinking=False,
    )


def load_model():
    if not torch.cuda.is_available():
        raise SystemExit("No GPU. In Colab: Runtime > Change runtime type > L4 (or T4).")
    # T4 has no native bfloat16, so it uses float16 for inference.
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported(False) else torch.float16
    return AutoModelForImageTextToText.from_pretrained(
        MODEL, revision=REVISION, dtype=dtype, device_map={"": 0}
    )


def read_image(model, processor, image: Image.Image) -> str:
    inputs = encode(processor, image).to(model.device)
    with torch.inference_mode():
        tokens = model.generate(**inputs, max_new_tokens=2048, do_sample=False)
    reply = tokens[0, inputs["input_ids"].shape[1] :]
    return processor.decode(reply, skip_special_tokens=True).strip()


def run(
    model,
    processor,
    data: Path,
    out: Path,
    limit: int | None,
    retry_scale: float | None = None,
) -> None:
    """Predict every image. Safe to stop and restart: finished images are skipped.

    With retry_scale, an answer that fails the checks is read once more from an enlarged
    image. The second answer is used only if it passes every check.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    done = {row["image"] for row in read_jsonl(out)} if out.exists() else set()
    rows = [r for r in read_jsonl(data / "answers.jsonl")[:limit] if r["image"] not in done]
    model.eval()
    with out.open("a", encoding="utf-8") as sink:
        for count, row in enumerate(rows, 1):
            start = time.perf_counter()
            image = Image.open(data / row["image"]).convert("RGB")
            output = read_image(model, processor, image)
            record = {"image": row["image"], "output": output}
            if retry_scale and check_invoice(read_answer(output)):
                size = (
                    round(image.width * retry_scale),
                    round(image.height * retry_scale),
                )
                larger = image.resize(size, Image.Resampling.LANCZOS)
                second = read_image(model, processor, larger)
                record |= {"first_output": output, "second_output": second}
                if not check_invoice(read_answer(second)):
                    record["output"] = second
            seconds = record["seconds"] = round(time.perf_counter() - start, 2)
            sink.write(json.dumps(record) + "\n")
            sink.flush()
            print(f"{count}/{len(rows)} {row['image']} {seconds}s", flush=True)


class Invoices(torch.utils.data.Dataset):
    """Training examples where only the JSON reply counts towards the loss."""

    def __init__(self, processor, data: Path, rows: list[dict]):
        self.processor, self.data, self.rows = processor, data, rows

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, index: int) -> dict:
        row = self.rows[index]
        image = Image.open(self.data / row["image"]).convert("RGB")
        prompt = encode(self.processor, image)["input_ids"]
        # The prompt asks for the date as printed, so teach that and not the ISO date.
        day = date.fromisoformat(row["answer"]["invoice_date"])
        answer = row["answer"] | {"invoice_date": day.strftime(LAYOUTS[row["layout"]]["date"])}
        full = encode(self.processor, image, json.dumps(answer, ensure_ascii=False))
        length = prompt.shape[1]
        if not torch.equal(full["input_ids"][:, :length], prompt):
            raise ValueError("the training prompt differs from the prompt used by run()")
        # Compute scores only for the reply. The vocabulary has 248,320 entries, so scoring
        # every image token as well would waste gigabytes of GPU memory.
        labels = full["input_ids"][:, length - 1 :].clone()
        labels[:, 0] = -100
        return {**full, "labels": labels, "logits_to_keep": labels.shape[1]}


def train(model, processor, data: Path, out: Path, epochs: float, resume: bool) -> None:
    from peft import LoraConfig, get_peft_model
    from transformers import Trainer, TrainingArguments

    rows = read_jsonl(data / "answers.jsonl")
    held_back = max(1, len(rows) // 10)
    model = get_peft_model(
        model,
        LoraConfig(
            r=16,
            lora_alpha=16,
            # Language layers only; the vision part stays as released.
            target_modules=r".*language_model\..*\.(q_proj|k_proj|v_proj|o_proj|up_proj|down_proj|gate_proj)",
        ),
    )
    model.print_trainable_parameters()
    model.enable_input_require_grads()
    cuda = torch.cuda.is_available()
    trainer = Trainer(
        model=model,
        args=TrainingArguments(
            output_dir=str(out / "checkpoints"),
            num_train_epochs=epochs,
            per_device_train_batch_size=1,
            per_device_eval_batch_size=1,
            gradient_accumulation_steps=4,
            gradient_checkpointing=True,
            learning_rate=1e-4,
            warmup_steps=5,
            bf16=cuda,
            logging_steps=5,
            eval_strategy="epoch",
            save_strategy="epoch",
            save_total_limit=2,
            load_best_model_at_end=True,
            metric_for_best_model="eval_loss",
            greater_is_better=False,
            prediction_loss_only=True,
            remove_unused_columns=False,
            report_to="none",
            seed=1,
        ),
        train_dataset=Invoices(processor, data, rows[held_back:]),
        eval_dataset=Invoices(processor, data, rows[:held_back]),
        data_collator=lambda batch: batch[0],
    )
    # This model ignores the Trainer's token count, so let the Trainer average the loss itself.
    trainer.model_accepts_loss_kwargs = False
    trainer.train(resume_from_checkpoint=resume)
    trainer.save_model(str(out))
    print(f"adapter saved in {out}")


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    run_args = commands.add_parser("run")
    run_args.add_argument("--data", type=Path, default=Path("data/test"))
    run_args.add_argument("--out", type=Path, required=True)
    run_args.add_argument("--adapter", type=Path)
    run_args.add_argument("--limit", type=int)
    run_args.add_argument(
        "--retry-scale",
        type=float,
        help="reread failed invoices enlarged this much, e.g. 1.5",
    )
    train_args = commands.add_parser("train")
    train_args.add_argument("--data", type=Path, required=True)
    train_args.add_argument("--out", type=Path, required=True)
    train_args.add_argument("--epochs", type=float, default=3)
    train_args.add_argument("--resume", action="store_true")
    args = parser.parse_args()

    processor = AutoProcessor.from_pretrained(MODEL, revision=REVISION)
    model = load_model()
    if args.command == "train":
        if not torch.cuda.is_bf16_supported(False):
            raise SystemExit("Training needs an L4 or A100; a T4 is only enough for run.")
        train(model, processor, args.data, args.out, args.epochs, args.resume)
        return
    if args.adapter:
        from peft import PeftModel

        model = PeftModel.from_pretrained(model, str(args.adapter))
    run(model, processor, args.data, args.out, args.limit, args.retry_scale)


if __name__ == "__main__":
    main()
