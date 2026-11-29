"""Isolated, same-corpus MedCPT, BM25 and hybrid diagnostic on BEIR NFCorpus."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import resource
import sqlite3
from statistics import mean, median
import subprocess
import sys
import tempfile
from time import perf_counter
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener
import venv
import zipfile


MODELS = {
    "query": ("MedCPT-Query-Encoder", "d83a36cc6b8e3a5c5e9d9d6ba156808c1643dcbc",
              "19d78c0d5eaee2f81e6c47c5425bbadcc0c6af016cbb5da4a000d64e59d6e342"),
    "article": ("MedCPT-Article-Encoder", "d05a736da4bb84ee4057b7f7999485be6ed85465",
                "a5d5ffe4d8666c1d0aa15f371b94fc3492ca8f927e5621abd4b3ee9fc845b0f3"),
}
MODEL_FILES = ("model.safetensors", "config.json", "tokenizer.json", "tokenizer_config.json",
               "special_tokens_map.json", "added_tokens.json", "vocab.txt")
WHEELS = ("torch==2.9.1", "transformers==5.24.1", "numpy==2.4.4")
CORE_WHEEL_HASHES = {
    "torch-2.9.1-cp313-none-macosx_11_0_arm64.whl":
        "2c14b3da5df416cf9cb5efab83aa3056f5b8cd8620b8fde81b4987ecab730587",
    "transformers-5.24.1-py3-none-any.whl":
        "505b39d3e45a3715f3acb81b858eb245ce1a462373b7f99e26f0dcd41ed4cd0f",
}
CORPUS_URL = "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/nfcorpus.zip"
CORPUS_MD5 = "a89dba18a62ef92f7d323ec890a0d38d"
CORPUS_SIZE = 3633
TEST_SIZE = 323
DIMENSIONS = 768
K = 100
RRF_OFFSET = 60
MIB = 1024 * 1024
MAX_TRANSFER = 1280 * MIB
HOSTS = frozenset({"huggingface.co", "cdn-lfs.huggingface.co", "cdn-lfs.hf.co", "cdn-lfs-us-1.hf.co", "us.aws.cdn.hf.co",
                   "cas-bridge.xethub.hf.co", "public.ukp.informatik.tu-darmstadt.de"})
TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
ARMS = ("bm25", "medcpt", "hybrid_rrf")


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def digest(path, name="sha256"):
    with path.open("rb") as source:
        return hashlib.file_digest(source, name).hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


def write_json(path, data):
    if path.exists():
        raise ValueError(f"Choose a new output path: {path.name}.")
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as target:
        temp = Path(target.name)
        try:
            json.dump(data, target, ensure_ascii=False, indent=2, allow_nan=False)
            target.write("\n")
            target.flush()
            os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def jsonl(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def _approved_url(url):
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.hostname not in HOSTS or parts.username is not None
            or parts.password is not None or parts.port not in (None, 443)):
        raise ValueError("Download target or redirect outside the fixed official HTTPS endpoints.")


class _PinnedRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _approved_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, target, limit):
    _approved_url(url)
    opener = build_opener(ProxyHandler({}), _PinnedRedirect())
    received = 0
    with opener.open(url, timeout=120) as source, target.open("xb") as output:
        length = source.headers.get("Content-Length")
        if length and int(length) > limit:
            raise ValueError(f"Official asset exceeds its size limit: {target.name}.")
        while block := source.read(MIB):
            received += len(block)
            if received > limit:
                raise ValueError(f"Official asset exceeds its size limit: {target.name}.")
            output.write(block)
    return received


def _unpack_corpus(archive, assets):
    if digest(archive, "md5") != CORPUS_MD5:
        raise ValueError("NFCorpus archive does not match the published integrity value.")
    with zipfile.ZipFile(archive) as bundle:
        for name, target, limit in (
            ("nfcorpus/corpus.jsonl", "corpus.jsonl", 16),
            ("nfcorpus/queries.jsonl", "all-queries.jsonl", 4),
            ("nfcorpus/qrels/test.tsv", "test-qrels.tsv", 2),
        ):
            entry = bundle.getinfo(name)
            if entry.file_size > limit * MIB:
                raise ValueError(f"NFCorpus member exceeds its size limit: {name}.")
            (assets / target).write_bytes(bundle.read(entry))
    _unique_ids(jsonl(assets / "corpus.jsonl"), CORPUS_SIZE, text_optional=True)
    # The official split is defined by the first TSV column. Only the IDs and
    # query text cross into the retrieval input. No relevance grades are copied.
    with (assets / "test-qrels.tsv").open(encoding="utf-8") as source:
        if source.readline().rstrip().split("\t") != ["query-id", "corpus-id", "score"]:
            raise ValueError("Unexpected NFCorpus judgment header.")
        test_ids = {line.partition("\t")[0] for line in source if line.strip()}
    queries = [{"_id": row["_id"], "text": row["text"]} for row in jsonl(assets / "all-queries.jsonl")
               if row["_id"] in test_ids]
    if set(_unique_ids(queries, TEST_SIZE)) != test_ids:
        raise ValueError("The NFCorpus test query membership is incomplete.")
    (assets / "test-queries.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in queries), encoding="utf-8")


def _prepare_root(path):
    root = Path(tempfile.gettempdir()).resolve()
    physical_tmp = Path("/private/tmp").resolve()
    assets = path.resolve()
    if assets.parent not in {root, physical_tmp} or not assets.name.startswith("hippo-medcpt-"):
        raise ValueError("Choose a new hippo-medcpt-* directory directly under the temporary directory.")
    assets.mkdir(mode=0o700)
    return assets


def prepare(args):
    """The only CLI step that downloads assets or installs packages."""
    if sys.platform != "darwin" or platform.machine() != "arm64" or sys.version_info[:2] != (3, 13):
        raise ValueError("This preparation lock is specifically for macOS ARM64 and Python 3.13.")
    assets = _prepare_root(args.assets)
    archive = assets / "nfcorpus.zip"
    print("Fetching the fixed publisher BEIR NFCorpus archive", flush=True)
    transferred = download(CORPUS_URL, archive, 12 * MIB)
    _unpack_corpus(archive, assets)
    for role, (repo, revision, expected) in MODELS.items():
        path = assets / role
        path.mkdir()
        for name in MODEL_FILES:
            url = f"https://huggingface.co/ncbi/{repo}/resolve/{revision}/{name}"
            print(f"Fetching pinned official {role} {name}", flush=True)
            transferred += download(url, path / name, (450 if name.endswith(".safetensors") else 2) * MIB)
        if digest(path / "model.safetensors") != expected:
            raise ValueError(f"Official {role} encoder SHA-256 mismatch.")
    venv.EnvBuilder(with_pip=True).create(assets / "venv")
    python = assets / "venv" / "bin" / "python"
    wheelhouse = assets / "wheels"
    wheelhouse.mkdir()
    child_env = {"PATH": os.defpath, "LANG": "en_US.UTF-8", "PIP_CONFIG_FILE": os.devnull,
                 "TMPDIR": str(assets), "PYTHONDONTWRITEBYTECODE": "1"}
    pip = [str(python), "-I", "-m", "pip", "--isolated", "--disable-pip-version-check", "--no-cache-dir"]
    subprocess.run([*pip, "download", "--only-binary=:all:", "--index-url", "https://pypi.org/simple", "--retries", "1",
                    "--dest", str(wheelhouse), *WHEELS], env=child_env, check=True, cwd=assets)
    wheels = sorted(wheelhouse.glob("*.whl"))
    if not wheels or len(wheels) != len(list(wheelhouse.iterdir())):
        raise ValueError("The isolated wheelhouse must contain only binary wheels.")
    transferred += sum(path.stat().st_size for path in wheels)
    if transferred > MAX_TRANSFER:
        raise ValueError("Downloaded assets exceed the approved diagnostic transfer budget.")
    wheel_hashes = {path.name: digest(path) for path in wheels}
    if any(wheel_hashes.get(name) != expected for name, expected in CORE_WHEEL_HASHES.items()):
        raise ValueError("A primary runtime wheel does not match its publisher checksum.")
    lock = assets / "wheel-lock.txt"
    lock.write_text("".join(f"{(wheelhouse / name).as_uri()} --hash=sha256:{value}\n"
                            for name, value in wheel_hashes.items()), encoding="utf-8")
    subprocess.run([*pip, "install", "--no-index", "--no-deps", "--only-binary=:all:", "--require-hashes",
                    "-r", str(lock)], env=child_env, check=True, cwd=assets)
    subprocess.run([*pip, "check"], env=child_env, check=True, cwd=assets)
    hashes = {name: digest(assets / name) for name in ("corpus.jsonl", "test-queries.jsonl", "test-qrels.tsv")}
    hashes.update({f"{role}/{name}": digest(assets / role / name) for role in MODELS for name in MODEL_FILES})
    write_json(assets / "prepared.json", {
        "prepared_at_utc": utc_now(), "corpus": CORPUS_URL, "corpus_md5": CORPUS_MD5,
        "corpus_terms": "Isolated local research diagnostic; no redistribution of publisher text.",
        "corpus_sha256": digest(archive), "model_revisions": {key: value[1] for key, value in MODELS.items()},
        "assets_sha256": hashes, "wheels_sha256": wheel_hashes, "transfer_bytes": transferred,
    })
    print(f"Prepared isolated assets ({transferred:,} bytes).", flush=True)


def _unique_ids(rows, expected=None, *, text_optional=False):
    ids = [row.get("_id") for row in rows]
    if (not rows or (expected is not None and len(rows) != expected)
            or any(not isinstance(ident, str) or not ident.strip() for ident in ids) or len(set(ids)) != len(ids)):
        raise ValueError("Unexpected document or query IDs in the fixed corpus.")
    for row in rows:
        if not isinstance(row.get("text"), str) or not isinstance(row.get("title", ""), str):
            raise ValueError("Corpora and queries must contain plain text.")
        if not (row["text"].strip() or text_optional and row.get("title", "").strip()):
            raise ValueError("Empty corpus record or query.")
    return ids


def _verify(assets, names):
    manifest = read_json(assets / "prepared.json")
    for name in names:
        if digest(assets / name) != manifest["assets_sha256"][name]:
            raise ValueError(f"Prepared input changed: {name}.")
    return manifest


def _offline_runtime():
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_DATASETS_OFFLINE="1",
                      HF_HUB_DISABLE_TELEMETRY="1", DISABLE_SAFETENSORS_CONVERSION="1",
                      TOKENIZERS_PARALLELISM="false")
    import numpy as np
    import torch
    from transformers import BertModel, BertTokenizerFast

    torch.set_num_threads(min(6, os.cpu_count() or 1))
    return np, torch, BertModel, BertTokenizerFast


def _encode(assets, role, rows, device, batch_size):
    np, torch, model_class, tokenizer_class = _offline_runtime()
    requested = "mps" if device == "auto" and torch.backends.mps.is_available() else device
    if requested == "auto":
        requested = "cpu"
    if requested == "mps" and not torch.backends.mps.is_available():
        raise ValueError("MPS was requested but is unavailable.")
    tokenizer = tokenizer_class.from_pretrained(assets / role, local_files_only=True, trust_remote_code=False)
    max_length = 64 if role == "query" else 512
    # Batches of similarly sized items minimize padding in article inference.
    order = list(range(len(rows))) if role == "query" else sorted(
        range(len(rows)), key=lambda i: len(rows[i]["text"]) + len(rows[i].get("title", "")))
    matrix = np.empty((len(rows), DIMENSIONS), dtype=np.float32)

    def infer(backend):
        model = model_class.from_pretrained(assets / role, local_files_only=True, trust_remote_code=False,
                                            use_safetensors=True).eval().to(backend)
        timings = [None] * len(rows)
        with torch.inference_mode():
            for index in range(0, len(rows), batch_size):
                batch = order[index:index + batch_size]
                start = perf_counter()
                texts = [rows[i]["text"] for i in batch]
                if role == "article":
                    inputs = tokenizer([rows[i].get("title", "") for i in batch], texts, truncation=True,
                                       padding=True, return_tensors="pt", max_length=max_length)
                else:
                    inputs = tokenizer(texts, truncation=True, padding=True, return_tensors="pt",
                                       max_length=max_length)
                inputs = {name: tensor.to(backend) for name, tensor in inputs.items()}
                matrix[batch] = model(**inputs).last_hidden_state[:, 0, :].float().cpu().numpy()
                elapsed = (perf_counter() - start) / len(batch)
                for i in batch:
                    timings[i] = elapsed
                if role == "article" and (index == 0 or (index // batch_size) % 32 == 31 or index + len(batch) == len(rows)):
                    print(f"Encoded {index + len(batch)}/{len(rows)} documents ({backend})", flush=True)
        return timings

    start = perf_counter()
    fallback = False
    try:
        timings = infer(requested)
    except (RuntimeError, NotImplementedError):
        if device != "auto" or requested != "mps":
            raise
        fallback = True
    # Retry the whole matrix after releasing objects held by the MPS traceback.
    if fallback:
        torch.mps.empty_cache()
        requested = "cpu"
        print("MPS inference was unavailable. Retrying the complete encoder pass on CPU.", flush=True)
        timings = infer(requested)
    if not np.isfinite(matrix).all():
        raise ValueError("Encoder returned nonfinite vectors.")
    return matrix, {"device": requested, "mps_fallback": fallback, "batch_size": batch_size,
                    "elapsed_seconds": round(perf_counter() - start, 6), "seconds_per_item": timings,
                    "torch": torch.__version__, "numpy": np.__version__}


def _resources():
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return {"peak_rss_bytes": usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024),
            "cpu_user_seconds": usage.ru_utime, "cpu_system_seconds": usage.ru_stime}


def index(args):
    assets = args.assets.resolve()
    _verify(assets, ["corpus.jsonl", *(f"article/{name}" for name in MODEL_FILES)])
    output = assets / "article-index.npy"
    manifest_path = assets / "article-index.json"
    if output.exists() or manifest_path.exists():
        raise ValueError("Index artifacts already exist. Use a distinct preparation directory.")
    docs = jsonl(assets / "corpus.jsonl")
    ids = _unique_ids(docs, CORPUS_SIZE, text_optional=True)
    matrix, timings = _encode(assets, "article", docs, args.device, args.batch_size)
    import numpy as np

    with output.open("xb") as target:
        np.save(target, matrix, allow_pickle=False)
    timings.pop("seconds_per_item")
    write_json(manifest_path, {"completed_at_utc": utc_now(), "document_ids": ids,
                               "prepared_sha256": digest(assets / "prepared.json"),
                               "matrix_sha256": digest(output), "dimensions": DIMENSIONS,
                               "matrix_bytes": output.stat().st_size, "encoder": timings, "resources": _resources()})
    print(f"Indexed all {len(ids):,} documents on {timings['device']} in {timings['elapsed_seconds']:.1f}s.",
          flush=True)


def _build_lexical(docs):
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE VIRTUAL TABLE docs USING fts5(id UNINDEXED, title, body, tokenize='porter unicode61')")
    connection.executemany("INSERT INTO docs VALUES (?, ?, ?)", ((doc["_id"], doc.get("title", ""), doc["text"])
                                                                for doc in docs))
    return connection


def lexical_rank(connection, query, limit):
    tokens = list(dict.fromkeys(TOKEN.findall(query.casefold())))
    if not tokens:
        return []
    expression = " OR ".join(f'"{token}"' for token in tokens)
    return [row[0] for row in connection.execute(
        "SELECT id FROM docs WHERE docs MATCH ? ORDER BY bm25(docs), rowid LIMIT ?", (expression, limit))]


def dense_rank(matrix, ids, vector, limit):
    import numpy as np

    scores = matrix @ vector
    return [ids[int(i)] for i in np.argsort(-scores, kind="stable")[:limit]]


def fuse_rankings(rankings, limit):
    scores = defaultdict(float)
    for candidates in rankings:
        for rank, ident in enumerate(dict.fromkeys(candidates), 1):
            scores[ident] += 1 / (RRF_OFFSET + rank)
    return sorted(scores, key=lambda ident: (-scores[ident], ident))[:limit]


def _timing(values):
    sorted_values = sorted(values)
    return {"p50_ms": round(1000 * median(sorted_values), 3),
            "p95_ms": round(1000 * sorted_values[math.ceil(0.95 * len(sorted_values)) - 1], 3)}


def run(args):
    """Search the fixed corpus without reading the qrels file."""
    import numpy as np

    assets = args.assets.resolve()
    manifest = _verify(assets, ["corpus.jsonl", "test-queries.jsonl", *(f"query/{name}" for name in MODEL_FILES)])
    index_path = assets / "article-index.json"
    article_index = read_json(index_path)
    matrix_path = assets / "article-index.npy"
    if (article_index["prepared_sha256"] != digest(assets / "prepared.json")
            or article_index["matrix_sha256"] != digest(matrix_path)):
        raise ValueError("The article index does not match the sealed preparation.")
    mat = np.load(matrix_path, mmap_mode="r", allow_pickle=False)
    docs = jsonl(assets / "corpus.jsonl")
    ids = _unique_ids(docs, CORPUS_SIZE, text_optional=True)
    if ids != article_index["document_ids"] or mat.shape != (len(ids), DIMENSIONS) or mat.dtype != np.float32:
        raise ValueError("Article vector matrix is misaligned with the fixed corpus.")
    queries = jsonl(assets / "test-queries.jsonl")
    query_ids = _unique_ids(queries, TEST_SIZE)
    if args.out.exists():
        raise ValueError("Choose a new output path for sealed observations.")
    started = utc_now()
    construction = perf_counter()
    lexical = _build_lexical(docs)
    lexical_setup_seconds = perf_counter() - construction
    vec, encoder = _encode(assets, "query", queries, args.device, args.batch_size)
    encoder_seconds = encoder.pop("seconds_per_item")
    latencies = defaultdict(list)
    rows = []
    try:
        for i, identifier in enumerate(query_ids):
            start = perf_counter()
            bm25 = lexical_rank(lexical, queries[i]["text"], K)
            lexical_seconds = perf_counter() - start
            start = perf_counter()
            dense = dense_rank(mat, ids, vec[i], K)
            dense_seconds = perf_counter() - start
            start = perf_counter()
            hybrid = fuse_rankings((bm25, dense), K)
            fusion_seconds = perf_counter() - start
            latencies["bm25"].append(lexical_seconds)
            latencies["query_encoding"].append(encoder_seconds[i])
            latencies["dense_scan"].append(dense_seconds)
            latencies["medcpt"].append(encoder_seconds[i] + dense_seconds)
            latencies["hybrid_rrf"].append(lexical_seconds + encoder_seconds[i] + dense_seconds + fusion_seconds)
            rows.append({"query_id": identifier, "bm25": bm25, "medcpt": dense, "hybrid_rrf": hybrid})
    finally:
        lexical.close()
    write_json(args.out, {"started_at_utc": started, "finished_at_utc": utc_now(), "queries": rows,
                          "corpus_documents": len(ids), "candidate_depth": K, "query_encoder": encoder,
                          "lexical_build_seconds": lexical_setup_seconds, "article_index": article_index["encoder"],
                          "latency": {arm: _timing(times) for arm, times in latencies.items()},
                          "resources": _resources(), "prepared_sha256": digest(assets / "prepared.json"),
                          "index_sha256": digest(index_path), "queries_sha256": manifest["assets_sha256"]["test-queries.jsonl"]})
    print(f"Sealed {len(rows)} queries at SHA-256 {digest(args.out)}.", flush=True)


def _judgments(path):
    qrels = defaultdict(dict)
    with path.open(encoding="utf-8") as source:
        rows = csv.DictReader(source, delimiter="\t")
        if rows.fieldnames != ["query-id", "corpus-id", "score"]:
            raise ValueError("Unexpected NFCorpus judgment header.")
        for row in rows:
            query, doc, grade = row["query-id"], row["corpus-id"], int(row["score"])
            if not query or not doc or grade < 0 or (doc in qrels[query] and qrels[query][doc] != grade):
                raise ValueError("Invalid NFCorpus judgment.")
            qrels[query][doc] = grade
    return qrels


def _dcg(grades):
    return sum(grade / math.log2(rank + 2) for rank, grade in enumerate(grades))


def retrieval_metrics(ranked, judged):
    grades = [judged.get(ident, 0) for ident in ranked[:10]]
    ideal = _dcg(sorted(judged.values(), reverse=True)[:10])
    relevant = {ident for ident, grade in judged.items() if grade > 0}
    if not relevant:
        raise ValueError("Retrieval metrics require at least one relevant judgment.")
    return {"ndcg@10": _dcg(grades) / ideal,
            "precision@10": sum(grade > 0 for grade in grades) / 10,
            "recall@10": len(relevant.intersection(ranked[:10])) / len(relevant),
            "recall@100": len(relevant.intersection(ranked[:100])) / len(relevant)}


def _averages(rows):
    return {key: round(mean(row[key] for row in rows), 6) for key in rows[0]} if rows else {}


def score(args):
    if digest(args.observations) != args.seal:
        raise ValueError("Observations do not match the retrieval seal.")
    raw = read_json(args.observations)
    if not raw.get("finished_at_utc"):
        raise ValueError("Finish retrieval before reading the judgments.")
    assets = args.assets.resolve()
    expected = _verify(assets, ("test-qrels.tsv", "test-queries.jsonl"))
    index_path = assets / "article-index.json"
    if (raw["prepared_sha256"] != digest(assets / "prepared.json")
            or raw["index_sha256"] != digest(index_path)
            or raw["queries_sha256"] != expected["assets_sha256"]["test-queries.jsonl"]):
        raise ValueError("Scoring inputs differ from the sealed retrieval inputs.")
    ids = set(read_json(index_path)["document_ids"])
    qrels = _judgments(assets / "test-qrels.tsv")
    observed = raw["queries"]
    if len(observed) != TEST_SIZE or {row["query_id"] for row in observed} != set(qrels):
        raise ValueError("Query IDs must match the complete official test split.")
    coverage = Counter()
    all_scores = defaultdict(list)
    conditional = defaultdict(list)
    audit = []
    for row in observed:
        name = row["query_id"]
        relevant = {ident: grade for ident, grade in qrels[name].items() if grade > 0}
        covered = {ident: grade for ident, grade in relevant.items() if ident in ids}
        if not relevant:
            raise ValueError("Each official test query must have a positive judgment.")
        coverage["positive_query_document_pairs"] += len(relevant)
        coverage["in_corpus_positive_pairs"] += len(covered)
        coverage["queries_with_any_coverage"] += bool(covered)
        coverage["queries_fully_covered"] += len(covered) == len(relevant)
        for arm in ARMS:
            ranked = row[arm]
            if len(ranked) > K or len(set(ranked)) != len(ranked) or not set(ranked) <= ids:
                raise ValueError(f"Invalid sealed result list in {arm}.")
            all_scores[arm].append(retrieval_metrics(ranked, relevant))
            if covered:
                conditional[arm].append(retrieval_metrics(ranked, covered))
        if covered:
            lexical_top = set(row["bm25"][:10])
            dense_top = set(row["medcpt"][:10])
            hybrid_top = set(row["hybrid_rrf"][:10])
            audit.append({"query_id": name, "dense_only": len((dense_top - lexical_top) & covered.keys()),
                          "lexical_only": len((lexical_top - dense_top) & covered.keys()),
                          "hybrid_new_vs_bm25": len((hybrid_top - lexical_top) & covered.keys())})
    summary = {arm: {"all": _averages(all_scores[arm]), "within_corpus": _averages(conditional[arm])}
               for arm in ARMS}
    write_json(args.out, {"dataset": "BEIR NFCorpus, official test split", "source": CORPUS_URL,
                          "provenance": "Boteva et al. ECIR 2016; Thakur et al. NeurIPS 2021 BEIR conversion",
                          "scope": "Nutrition-focused, link-derived relevance judgments; no surgical qualification.",
                          "documents": raw["corpus_documents"], "test_queries": len(observed), "coverage": dict(coverage),
                          "metrics": summary, "seals": {"observations_sha256": args.seal,
                                                        "qrels_sha256": digest(assets / "test-qrels.tsv")},
                          "retrieval": {key: raw[key] for key in ("candidate_depth", "query_encoder", "article_index",
                                                                  "lexical_build_seconds", "latency", "resources", "prepared_sha256",
                                                                  "index_sha256", "queries_sha256")},
                          "incremental_at_10_totals": {key: sum(row[key] for row in audit)
                                                       for key in ("dense_only", "lexical_only", "hybrid_new_vs_bm25")},
                          "incremental_at_10_by_query": audit})
    print(json.dumps(summary, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, action in (("prepare", prepare), ("index", index), ("run", run), ("score", score)):
        command = commands.add_parser(name)
        command.add_argument("--assets", required=True, type=Path)
        command.set_defaults(action=action)
        if name in {"run", "index"}:
            command.add_argument("--device", choices=("auto", "cpu", "mps"), default="auto")
            command.add_argument("--batch-size", type=int, choices=range(1, 65), default=16 if name == "index" else 1)
        if name in {"run", "score"}:
            command.add_argument("--out", required=True, type=Path)
        if name == "score":
            command.add_argument("--observations", required=True, type=Path)
            command.add_argument("--seal", required=True)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
