from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gateway.app.db import DEFAULT_POLICIES  # noqa: E402
from gateway.app.services.pii_engine import redact_pii  # noqa: E402


def scrub_text(text: str) -> str:
    masked, vault = redact_pii(text, dict(DEFAULT_POLICIES))
    vault.wipe()
    return masked


def convert_to_chatml(input_path: Path, output_path: Path, system_prompt: str) -> int:
    rows: list[dict[str, str]] = []
    if input_path.suffix.lower() == ".csv":
        with input_path.open("r", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            for r in reader:
                q = (r.get("question") or r.get("instruction") or r.get("input") or "").strip()
                a = (r.get("answer") or r.get("output") or r.get("response") or "").strip()
                if q and a:
                    rows.append({"q": q, "a": a})
    else:
        with input_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                q = (obj.get("question") or obj.get("instruction") or obj.get("prompt") or "").strip()
                a = (obj.get("answer") or obj.get("output") or obj.get("completion") or "").strip()
                if q and a:
                    rows.append({"q": q, "a": a})

    output_path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with output_path.open("w", encoding="utf-8") as out:
        for item in rows:
            record = {
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": scrub_text(item["q"])},
                    {"role": "assistant", "content": scrub_text(item["a"])},
                ]
            }
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare PII-scrubbed ChatML JSONL for SIYAJ QLoRA training")
    parser.add_argument("--input", required=True, help="CSV or JSONL with question/answer columns")
    parser.add_argument("--output", default="training/sijaj_train.jsonl", help="Output ChatML JSONL path")
    parser.add_argument(
        "--system",
        default="You are SIYAJ Executive Corporate Finance & Logistics AI Analyst. Answer accurately in Arabic or English.",
    )
    args = parser.parse_args()
    cnt = convert_to_chatml(Path(args.input), Path(args.output), args.system)
    print(f"Prepared {cnt} PII-scrubbed training examples -> {args.output}")


if __name__ == "__main__":
    main()
