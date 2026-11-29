"""Run the approved MedCPT Cross-Encoder offline on the frozen HSRE candidates."""

import argparse
import json
import os
from pathlib import Path
import socket
import sys
from tempfile import NamedTemporaryFile
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from scripts.eval_hsre_cross_encoder import MODEL, REVISION, SMALL_FILES, WEIGHTS, WEIGHTS_SHA256
from scripts.eval_hsre_dense import _resources, digest, read_json, utc_now, write_json


OFFLINE = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1",
           "DISABLE_SAFETENSORS_CONVERSION": "1", "TOKENIZERS_PARALLELISM": "false"}


def _no_network(*args, **kwargs):
    raise OSError("Network is disabled for local ranking inference.")


def _sealed(path):
    value = digest(path)
    data = read_json(path)
    if path.with_suffix(".sha256").read_text().strip() != value or not data.get("finished_at_utc"):
        raise ValueError("The Cross-Encoder requires sealed ranking inputs.")
    return value, data


def _checkpoint(path, data):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        staged = Path(handle.name)
        try:
            json.dump(data, handle, ensure_ascii=False, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def load_model(assets, threads):
    """Load only known architecture code and hash-verified tensor weights."""
    import torch
    from transformers import AutoTokenizer, BertConfig, BertForSequenceClassification

    receipt = read_json(assets / "prepared.json")
    if receipt["model"] != MODEL or receipt["revision"] != REVISION:
        raise ValueError("Cross-Encoder revision mismatch.")
    hashes = receipt["assets_sha256"]
    if set(hashes) != {*SMALL_FILES, WEIGHTS} or hashes[WEIGHTS] != WEIGHTS_SHA256 or any(
            digest(assets / name) != checksum for name, checksum in hashes.items()):
        raise ValueError("Cross-Encoder weights or tokenizer failed artifact integrity checks.")
    torch.set_num_threads(threads)
    config = BertConfig.from_json_file(assets / "config.json")
    if config.model_type != "bert" or config.num_labels != 1:
        raise ValueError("The pinned cross encoder must produce one relevance logit per pair.")
    model = BertForSequenceClassification(config)
    weights = torch.load(assets / WEIGHTS, weights_only=True, map_location="cpu")
    if "bert.embeddings.position_ids" in weights and "bert.embeddings.position_ids" not in model.state_dict():
        positions = weights.pop("bert.embeddings.position_ids")
        if positions.ndim != 2 or not torch.equal(positions[0], torch.arange(config.max_position_embeddings)):
            raise ValueError("Unexpected legacy BERT positional buffer.")
    model.load_state_dict(weights, strict=True)
    model.eval()
    tokenizer = AutoTokenizer.from_pretrained(assets, local_files_only=True, trust_remote_code=False)
    return torch, tokenizer, model


def _text(record):
    title = record.get("title", "").strip()
    abstract = record.get("abstract", [])
    body = abstract if isinstance(abstract, str) else " ".join(abstract)
    return f"{title}. {body}" if title else ""


def score_pairs(runtime, question, records):
    torch, tokenizer, model = runtime
    documents = [_text(record) for record in records]
    encoded = tokenizer([question] * len(documents), documents, truncation=True, padding=True,
                        return_tensors="pt", max_length=512)
    with torch.inference_mode():
        logits = model(**encoded).logits.flatten().tolist()
    return logits, int(encoded.attention_mask.sum())


def run(args):
    if args.out.exists() or not 1 <= args.batch <= 32 or not 1 <= args.threads <= 16:
        raise ValueError("Choose a new receipt with a bounded batch size and thread count.")
    freeze_hash, freeze = _sealed(args.freeze)
    metadata_hash, metadata = _sealed(args.metadata)
    if metadata["freeze_sha256"] != freeze_hash:
        raise ValueError("Metadata and discovery seals do not match.")
    records = metadata["records"]
    started = perf_counter()
    inputs = {"model": MODEL, "revision": REVISION, "weights_sha256": WEIGHTS_SHA256,
              "freeze_sha256": freeze_hash, "metadata_sha256": metadata_hash}
    output = {**inputs, "started_at_utc": utc_now(), "observations": [], "startup_samples_seconds": []}
    partial = args.out.with_suffix(".partial.json")
    if partial.exists():
        output = read_json(partial)
        if any(output[key] != value for key, value in inputs.items()) or [
            (row["id"], row["form"]) for row in output["observations"]
        ] != [(case["id"], case["form"]) for case in freeze["cases"][:len(output["observations"])]]:
            raise ValueError("Cross-Encoder checkpoint differs from the exact frozen prefix.")
        output.setdefault("startup_samples_seconds", [output["startup_seconds"]])
    with (patch.dict(os.environ, OFFLINE), patch.object(socket.socket, "connect", _no_network),
          patch.object(socket.socket, "connect_ex", _no_network), patch.object(socket, "getaddrinfo", _no_network)):
        runtime = load_model(args.assets, args.threads)
        output["startup_seconds"] = round(perf_counter() - started, 5)
        output["startup_samples_seconds"].append(output["startup_seconds"])
        print(f"Cross-Encoder loaded offline in {output['startup_seconds']} s", flush=True)
        for case in freeze["cases"][len(output["observations"]):]:
            case_start = perf_counter()
            pool = case["answer"]["unreranked_ids"]
            identifiers = [pid for pid in pool if records.get(pid, {}).get("title")]
            scores, batches = {}, []
            for offset in range(0, len(identifiers), args.batch):
                batch = identifiers[offset:offset + args.batch]
                before = perf_counter()
                values, tokens = score_pairs(runtime, case["question"], [records[pid] for pid in batch])
                if len(values) != len(batch):
                    raise ValueError("Cross-Encoder did not produce one logit per article.")
                scores.update(zip(batch, values))
                batches.append({"count": len(batch), "tokens": tokens,
                                "elapsed_seconds": round(perf_counter() - before, 6)})
            elapsed = round(perf_counter() - case_start, 6)
            output["observations"].append({"id": case["id"], "form": case["form"], "scores": scores,
                                           "batches": batches, "elapsed_seconds": elapsed,
                                           "missing_metadata": sorted(set(pool) - scores.keys())})
            _checkpoint(partial, output)
            print(case["id"], case["form"], len(scores), f"{elapsed:.2f}s", flush=True)
    output["resources"] = {**_resources(), "wall_seconds": round(perf_counter() - started, 4),
                           "batch_size": args.batch, "threads": args.threads, "device": "cpu",
                           "model_calls": sum(len(row["batches"]) for row in output["observations"]),
                           "tokens": sum(batch["tokens"] for row in output["observations"] for batch in row["batches"]),
                           "pairs": sum(len(row["scores"]) for row in output["observations"]),
                           "network_requests": 0, "inference_cost_usd": 0}
    output["finished_at_utc"] = utc_now()
    write_json(args.out, output)
    args.out.with_suffix(".sha256").write_text(digest(args.out) + "\n")
    partial.unlink(missing_ok=True)
    print(f"Sealed {args.out.name} {digest(args.out)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("freeze", "metadata", "assets", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=6)
    parser.add_argument("--batch", type=int, default=12)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
