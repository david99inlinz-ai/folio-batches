"""Create and check separate batches of text from an explicit JSONL export."""
import argparse
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import uuid


def encode(value):
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def messages(path):
    result = []
    with path.open(encoding="utf-8-sig") as stream:
        for line, raw in enumerate(stream, 1):
            if not raw.strip():
                continue
            where = f"{path.name}:{line}"
            try:
                row = json.loads(raw, object_pairs_hook=unique)
            except ValueError as exc:
                raise ValueError(f"{where}: invalid JSON record") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{where}: expected a record object")
            role = row.get("type")
            if role not in ("user", "assistant") or row.get("isMeta"):
                continue
            message = row.get("message")
            if not isinstance(message, dict):
                raise ValueError(f"{where}: invalid message object")
            body = message.get("content")
            if isinstance(body, str):
                blocks = [body]
            elif isinstance(body, list):
                blocks = []
                for block in body:
                    if not isinstance(block, dict) or not isinstance(block.get("type"), str):
                        raise ValueError(f"{where}: invalid content block")
                    if block["type"] == "text":
                        if not isinstance(block.get("text"), str):
                            raise ValueError(f"{where}: missing text")
                        blocks.append(block["text"])
            else:
                raise ValueError(f"{where}: expected text or a list of content blocks")
            for text in blocks:
                stripped = text.strip()
                if stripped and not (stripped.startswith("<system-reminder>") and stripped.endswith("</system-reminder>")):
                    result.append({"role": role, "text": text})
    return result


def build(source, output, batches=5, minimum=0, start=None, end=None):
    if not 1 <= batches <= 1000 or minimum < 0 or (start and end and start > end):
        raise ValueError("use 1 to 1000 batches, nonnegative minimum bytes and an ordered date range")
    if not source.is_dir() or source.is_symlink():
        raise ValueError("provide an explicit, ordinary source directory")
    if output.resolve().is_relative_to(source.resolve()):
        raise ValueError("keep the output directory outside the input tree")
    candidates = sorted((p for p in source.iterdir() if p.suffix == ".jsonl"), key=lambda p: p.name)
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".folio-", dir=output) as temp:
        stage = Path(temp) / "draft"
        stage.mkdir()
        records, omitted = [], []
        for path in candidates:
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"{path.name}: expected an ordinary file")
            stat = path.stat()
            day = datetime.fromtimestamp(stat.st_mtime, timezone.utc).date()
            if stat.st_size < minimum:
                reason = "below_min_bytes"
            elif (start and day < start) or (end and day > end):
                reason = "outside_date_range"
            else:
                parts = messages(path)
                after = path.stat()
                if (stat.st_size, stat.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    raise ValueError(f"{path.name}: changed during processing")
                if parts:
                    row = encode({"source": path.name, "messages": parts})
                    number = len(records) % batches + 1
                    with (stage / f"batch-{number:04d}.jsonl").open("ab") as batch:
                        batch.write(row)
                    records.append({"source": path.name, "batch": number, "texts": len(parts),
                                    "sha256": hashlib.sha256(row).hexdigest()})
                    continue
                reason = "no_eligible_text"
            omitted.append({"source": path.name, "reason": reason})
        manifest = {"format": "folio-batches/1", "inputs": [p.name for p in candidates],
                    "requested_batches": batches, "records": records, "omitted": omitted,
                    "min_bytes": minimum, "from_utc": str(start) if start else None,
                    "to_utc": str(end) if end else None}
        (stage / "manifest.json").write_bytes(encode(manifest))
        counts = check(stage)
        target = output / ("run-" + uuid.uuid4().hex)
        stage.rename(target)
        return {"run": str(target.resolve()), **counts}


def check(folder):
    manifest = folder / "manifest.json"
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError("expected a run with an ordinary manifest.json")
    index = json.loads(manifest.read_text(encoding="utf-8"), object_pairs_hook=unique)
    if not isinstance(index, dict) or index.get("format") != "folio-batches/1":
        raise ValueError("unrecognized manifest")
    wanted, entries, skipped, inputs = (index.get(k) for k in ("requested_batches", "records", "omitted", "inputs"))
    if type(wanted) is not int or not 1 <= wanted <= 1000:
        raise ValueError("invalid batch limit")
    if not isinstance(entries, list) or not isinstance(skipped, list) or not isinstance(inputs, list):
        raise ValueError("invalid manifest fields")
    if not all(isinstance(name, str) and name.endswith(".jsonl") for name in inputs):
        raise ValueError("invalid input names")
    if not all(isinstance(rec, dict) and isinstance(rec.get("source"), str) for rec in entries + skipped):
        raise ValueError("invalid input records")
    if len(set(inputs)) != len(inputs) or sorted(rec["source"] for rec in entries + skipped) != sorted(inputs):
        raise ValueError("input coverage mismatch")
    groups = {}
    for i, entry in enumerate(entries):
        number = i % wanted + 1
        if entry.get("batch") != number:
            raise ValueError("unexpected batch assignment")
        groups.setdefault(f"batch-{number:04d}.jsonl", []).append(entry)
    if {p.name for p in folder.iterdir()} != set(groups) | {"manifest.json"}:
        raise ValueError("missing or unexpected file in run")
    total = 0
    for filename, group in groups.items():
        path = folder / filename
        if path.is_symlink() or not path.is_file():
            raise ValueError("expected ordinary batch files")
        with path.open("rb") as stream:
            for entry in group:
                line = stream.readline()
                if not line or hashlib.sha256(line).hexdigest() != entry.get("sha256"):
                    raise ValueError(f"{filename}: changed or missing record")
                row = json.loads(line, object_pairs_hook=unique)
                if not isinstance(row, dict) or row.get("source") != entry["source"]:
                    raise ValueError(f"{filename}: wrong source")
                parts = row.get("messages")
                if not isinstance(parts, list) or not parts or len(parts) != entry.get("texts"):
                    raise ValueError(f"{filename}: message count mismatch")
                total += len(parts)
            if stream.read(1):
                raise ValueError(f"{filename}: extra record")
    return dict(inputs=len(inputs), included=len(entries), omitted=len(skipped), batches=len(groups), texts=total)


def main():
    parser = argparse.ArgumentParser(description="Build or audit isolated, local JSONL batches.")
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("build", help="write a separate verified run and print its path and counts")
    make.add_argument("source", type=Path)
    make.add_argument("output", type=Path)
    make.add_argument("--batches", type=int, default=5)
    make.add_argument("--min-bytes", type=int, default=0)
    make.add_argument("--from", dest="start", type=date.fromisoformat)
    make.add_argument("--to", dest="end", type=date.fromisoformat)
    audit = commands.add_parser("check", help="check a single run against its manifest")
    audit.add_argument("run", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "build":
            result = build(args.source, args.output, args.batches, args.min_bytes, args.start, args.end)
        else:
            result = check(args.run)
    except (OSError, ValueError, RecursionError) as exc:
        parser.exit(2, f"folio-batches: {exc}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
