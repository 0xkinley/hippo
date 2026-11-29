"""Compare MedCPT query inputs on a previously prepared independent corpus."""

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import re
from statistics import mean, median
import sys
from time import perf_counter
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from scripts import eval_hsre_dense as frozen
from scripts.validate_hsre_question_graph import validate_graph


EXPOSED = ROOT / "evals/literature/four-query-holdout"
REVIEWED = ROOT / "evals/literature/graph-compiler/graphs-reviewed.json"
QUESTION_FILES = tuple(EXPOSED / f"{group}-questions.json" for group in ("surgery", "general"))
JUDGMENT_FILES = tuple(EXPOSED / f"{group}-judgments.json" for group in ("surgery", "general"))
ARMS = ("bm25", "medcpt_question", "medcpt_reformulated", "medcpt_graph", "bm25_medcpt_rrf")
DENSE_INPUTS = {"medcpt_question": "question", "medcpt_reformulated": "reformulation", "medcpt_graph": "graph"}
FIELD_ORDER = ("population", "exposure", "comparison", "outcomes", "species", "strain", "sex", "time_frame")
ROLE_ORDER = ("condition", "population", "species", "intervention", "exposure", "measurement_method", "mediator",
              "comparator", "reference_standard", "outcome", "context", "strain", "sex", "study_design", "adjustment")
QUESTION_OPENING = re.compile(
    r"^(?:is it true that|is there an? (?:link|association) between|what is the relationship between|"
    r"what are the effects of|what are the benefits of|what are the risks of|how can I|how do I)\s+",
    re.IGNORECASE,
)
QUESTION_FILLER = re.compile(r"\b(?:a|an|the|does|did|do|can|could|would|should|is|are|was|were)\b",
                             re.IGNORECASE)
PMID = re.compile(r"[1-9][0-9]{0,11}")
PAGE = 10


def _compact(items):
    terms = {}
    for item in items:
        phrase = " ".join(item.split()).strip(" ,;?.")
        if phrase:
            terms.setdefault(phrase.casefold(), phrase)
    return "; ".join(terms.values())


def _graph_question(wording, graph):
    validate_graph(graph, expected_wording=wording)
    entities = {node["id"]: node["label"] for node in graph["entities"] if node["status"] != "unresolved"}
    bindings = [binding for frame in graph["frames"] for binding in frame["role_bindings"]]
    return _compact(entities[binding["entity_id"]] for role in ROLE_ORDER for binding in bindings
                    if binding["role"] == role and binding["entity_id"] in entities)


def _plain_reformulation(wording):
    # Leave content, connectors, quantities and negation intact.
    # Contractions can carry negation, so keep the whole word in that case.
    compact = QUESTION_OPENING.sub("", wording, count=1)
    def drop_filler(match):
        edge = compact[match.end():match.end() + 1]
        return match[0] if edge in {"'", "’", "-"} or match[0].isupper() and len(match[0]) > 1 else ""
    compact = QUESTION_FILLER.sub(drop_filler, compact)
    return _compact([compact]) or wording


def _pmid(document):
    url = urlsplit(document.get("metadata", {}).get("url", ""))
    if url.scheme not in ("http", "https") or url.username or url.password:
        return None
    path = unquote(url.path).strip("/").strip()
    if url.netloc == "www.ncbi.nlm.nih.gov" and path.startswith("pubmed/"):
        path = path.removeprefix("pubmed/")
    elif url.netloc != "pubmed.ncbi.nlm.nih.gov":
        return None
    return path if PMID.fullmatch(path) else None


def _questions(assets, include_official):
    graph_rows = frozen.read_json(REVIEWED)
    graphs = {row["case_id"]: row["graph"] for row in graph_rows}
    if len(graphs) != len(graph_rows):
        raise ValueError("Duplicate reviewed graph case ID.")
    rows = []
    for path in QUESTION_FILES:
        for case in frozen.read_json(path):
            for form in (case, *case.get("paraphrases", [])):
                wording = form["question"]
                compact = _compact(form["fields"].get(field, "") for field in FIELD_ORDER)
                graph = graphs.get(form["id"])
                rows.append({"panel": "exposed", "domain": case["domain"], "family": case["id"], "id": form["id"],
                             "question": wording, "reformulation": compact or wording,
                             "graph": _graph_question(wording, graph) if graph else None})
    if set(graphs) - {row["id"] for row in rows}:
        raise ValueError("A reviewed graph is missing its paired benchmark question.")
    if include_official:
        for row in frozen.jsonl(assets / "test-queries.jsonl"):
            wording = row["text"]
            compact = _plain_reformulation(wording)
            rows.append({"panel": "official", "domain": "nutrition", "family": row["_id"], "id": row["_id"],
                         "question": wording, "reformulation": compact, "graph": None})
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("Question IDs must be unique across panels.")
    return rows


def _input_hashes(assets, include_official):
    names = ["corpus.jsonl", *(f"query/{name}" for name in frozen.MODEL_FILES)]
    if include_official:
        names.append("test-queries.jsonl")
    manifest = frozen._verify(assets, names)
    matrix_path = assets / "article-index.npy"
    index_path = assets / "article-index.json"
    index = frozen.read_json(index_path)
    prepared_hash = frozen.digest(assets / "prepared.json")
    if index["prepared_sha256"] != prepared_hash or index["matrix_sha256"] != frozen.digest(matrix_path):
        raise ValueError("Article index integrity check failed.")
    for role, (_, revision, sha256) in frozen.MODELS.items():
        if (manifest["model_revisions"][role] != revision
                or manifest["assets_sha256"][f"{role}/model.safetensors"] != sha256):
            raise ValueError("Prepared encoders do not match the reviewed model pins.")
    return {
        "prepared": prepared_hash, "article_index": frozen.digest(index_path),
        "article_matrix": index["matrix_sha256"], "corpus": manifest["assets_sha256"]["corpus.jsonl"],
        "official_queries": manifest["assets_sha256"].get("test-queries.jsonl") if include_official else None,
        "reviewed_graphs": frozen.digest(REVIEWED), "questions": {p.name: frozen.digest(p) for p in QUESTION_FILES},
        "benchmark_script": frozen.digest(Path(__file__)), "encoder_script": frozen.digest(Path(frozen.__file__)),
    }


def _encoder(assets):
    _, torch, model_class, tokenizer_class = frozen._offline_runtime()
    tokenizer = tokenizer_class.from_pretrained(assets / "query", local_files_only=True, trust_remote_code=False)
    model = model_class.from_pretrained(assets / "query", local_files_only=True, trust_remote_code=False,
                                        use_safetensors=True).eval()

    def encode(query):
        tokens = tokenizer(query, truncation=False, verbose=False)["input_ids"]
        max_length = 64
        data = tokenizer(query, truncation=True, max_length=max_length, return_tensors="pt")
        with torch.inference_mode():
            vector = model(**data).last_hidden_state[0, 0, :].float().cpu().numpy()
        return vector, len(tokens) > max_length

    return encode


def _receipt(ranked, started, titles, *, encoding_seconds=0.0, truncated=False):
    page = [identifier for identifier in ranked[:PAGE] if identifier in titles]
    return {"ranked": ranked, "delivered": page, "seconds": round(perf_counter() - started, 6),
            "query_encoding_seconds": round(encoding_seconds, 6), "query_truncated": truncated}


def collect(args):
    """Run public corpus retrieval and seal observations before opening labels."""
    init_started = perf_counter()
    import numpy as np

    if args.out.exists():
        raise ValueError("Choose a new observations path.")
    started_at = frozen.utc_now()
    assets = args.assets.resolve()
    input_hashes = _input_hashes(assets, args.include_official)
    documents = frozen.jsonl(assets / "corpus.jsonl")
    ids = frozen._unique_ids(documents, frozen.CORPUS_SIZE, text_optional=True)
    matrix = np.load(assets / "article-index.npy", mmap_mode="r", allow_pickle=False)
    index = frozen.read_json(assets / "article-index.json")
    if ids != index["document_ids"] or matrix.shape != (len(ids), frozen.DIMENSIONS) or matrix.dtype != np.float32:
        raise ValueError("Article vectors and corpus records are misaligned.")
    titles = {doc["_id"] for doc in documents if doc["title"].strip()}
    crosswalk = {doc["_id"]: pmid for doc in documents if (pmid := _pmid(doc)) is not None}
    requested = set(ARMS) if args.cold_arm is None else {args.cold_arm}
    if "bm25_medcpt_rrf" in requested:
        requested.update(("bm25", "medcpt_question"))
    lexical_started = perf_counter()
    lexical = frozen._build_lexical(documents) if "bm25" in requested else None
    lexical_build_seconds = perf_counter() - lexical_started
    model_started = perf_counter()
    encode = _encoder(assets) if requested.intersection(DENSE_INPUTS) else None
    model_startup_seconds = perf_counter() - model_started
    observations = []
    calls = Counter()
    questions = _questions(assets, args.include_official)
    if args.cold_arm:
        questions = [next(question for question in questions if question["graph"])]
    cold_startup = perf_counter() - init_started
    cold_elapsed = None
    try:
        for question in questions:
            arms = {}
            if lexical is not None:
                start = perf_counter()
                bm25 = frozen.lexical_rank(lexical, question["question"], frozen.K)
                arms["bm25"] = _receipt(bm25, start, titles)
            for arm, field in DENSE_INPUTS.items():
                query = question[field]
                if query and arm in requested:
                    start = perf_counter()
                    vector, truncated = encode(query)
                    if not np.isfinite(vector).all():
                        raise ValueError("MedCPT returned a nonfinite query vector.")
                    encoded_seconds = perf_counter() - start
                    ranked = frozen.dense_rank(matrix, ids, vector, frozen.K)
                    arms[arm] = _receipt(ranked, start, titles, encoding_seconds=encoded_seconds, truncated=truncated)
                    calls[arm] += 1
            if "bm25_medcpt_rrf" in requested:
                start = perf_counter()
                hybrid = frozen.fuse_rankings((bm25, arms["medcpt_question"]["ranked"]), frozen.K)
                arms["bm25_medcpt_rrf"] = _receipt(hybrid, start, titles)
                # This is a serial standalone cost, including both searches and fusion.
                arms["bm25_medcpt_rrf"]["seconds"] += arms["bm25"]["seconds"] + arms["medcpt_question"]["seconds"]
            if args.cold_arm:
                cold_elapsed = perf_counter() - init_started
            observations.append({**question, "arms": arms})
            if len(observations) in (1, 28) or len(observations) % 64 == 0:
                print(f"Independent corpus queries observed: {len(observations)}", flush=True)
    finally:
        if lexical is not None:
            lexical.close()
    if _input_hashes(assets, args.include_official) != input_hashes:
        raise ValueError("Corpus, encoder, or inputs changed during retrieval.")
    result = {"started_at_utc": started_at, "finished_at_utc": frozen.utc_now(), "inputs_sha256": input_hashes,
              "source": frozen.CORPUS_URL, "corpus_documents": len(ids), "corpus_ids": ids,
              "pmid_crosswalk": crosswalk, "displayable_titles": len(titles), "candidate_depth": frozen.K,
              "include_official": args.include_official, "local_model_calls": dict(calls),
              "api_calls": 0, "api_cost_usd": 0, "new_download_bytes": 0,
              "cross_encoder_used": False, "resources": frozen._resources(),
              "model_startup_seconds": model_startup_seconds, "lexical_build_seconds": lexical_build_seconds,
              "prior_article_index_seconds": index["encoder"]["elapsed_seconds"],
              "cold_shared_initialization_seconds": cold_startup, "cold_arm": args.cold_arm,
              "cold_elapsed_seconds": cold_elapsed, "observations": observations}
    frozen.write_json(args.out, result)
    print(f"Dense retrieval sealed at SHA-256 {frozen.digest(args.out)}.", flush=True)


def _times(values):
    items = sorted(values)
    return ({"n": len(items), "p50_ms": 1000 * median(items), "p95_ms": 1000 * items[math.ceil(.95 * len(items)) - 1]}
            if items else {"n": 0, "p50_ms": None, "p95_ms": None})


def _grades(ranked, delivered, labels):
    relevant = set(labels)
    first = next((rank for rank, identifier in enumerate(ranked, 1) if identifier in relevant), None)
    return {
        "delivered_hit": bool(relevant.intersection(delivered)),
        "ranked_hit": first is not None,
        "recall": {str(k): len(relevant.intersection(ranked[:k])) / len(relevant) for k in (10, 50, 100)},
        "mrr": 1 / first if first else 0.0,
        "ndcg_at_10": frozen.retrieval_metrics(ranked, labels)["ndcg@10"],
    }


def _statistics(rows):
    if not rows:
        return None
    return {"questions": len(rows), "delivered_hits": sum(row["delivered_hit"] for row in rows),
            "pool_hits": sum(row["ranked_hit"] for row in rows), "mrr": mean(row["mrr"] for row in rows),
            "macro_recall": {k: mean(row["recall"][k] for row in rows) for k in ("10", "50", "100")},
            "ndcg_at_10": mean(row["ndcg_at_10"] for row in rows)}


def _canonical(ids, crosswalk):
    return list(dict.fromkeys(crosswalk.get(identifier, f"nfcorpus:{identifier}") for identifier in ids))


def _check_panel(data):
    ids = set(data["corpus_ids"])
    crosswalk = data["pmid_crosswalk"]
    if (len(ids) != data["corpus_documents"] or not set(crosswalk) <= ids
            or any(not PMID.fullmatch(pmid) for pmid in crosswalk.values())):
        raise ValueError("Invalid sealed corpus identities or PMID crosswalk.")
    for row in data["observations"]:
        for result in row["arms"].values():
            ranked, page = result["ranked"], result["delivered"]
            if (len(ranked) > frozen.K or len(set(ranked)) != len(ranked) or not set(ranked) <= ids
                    or len(set(page)) != len(page) or not set(page) <= set(ranked[:PAGE])):
                raise ValueError("Invalid sealed ranks or displayed page.")


def _labels(assets, include_official):
    labels = {row["id"]: {ref["pmid"]: 3 for ref in row["references"] if ref["relevance"] == 3}
              for path in JUDGMENT_FILES for row in frozen.read_json(path)}
    if include_official:
        official = frozen._judgments(assets / "test-qrels.tsv")
        labels.update({identifier: {doc: grade for doc, grade in grades.items() if grade > 0}
                       for identifier, grades in official.items()})
    return labels


def _score_group(rows, labels, available, crosswalk, official):
    coverage = Counter()
    grades = defaultdict(list)
    conditional = defaultdict(list)
    attempts = defaultdict(list)
    unique = defaultdict(set)
    for row in rows:
        label = labels[row["family"]]
        in_corpus = {doc: grade for doc, grade in label.items() if doc in available}
        coverage["reference_pairs"] += len(label)
        coverage["available_reference_pairs"] += len(in_corpus)
        coverage["questions_with_a_reference_in_corpus"] += bool(in_corpus)
        for arm, receipt in row["arms"].items():
            resolve = (lambda values: values) if official else (lambda values: _canonical(values, crosswalk))
            ranked, displayed = resolve(receipt["ranked"]), resolve(receipt["delivered"])
            lexical = resolve(row["arms"]["bm25"]["ranked"])
            grade = _grades(ranked, displayed, label) if label else None
            if grade is not None:
                grades[arm].append(grade)
            if in_corpus:
                conditional[arm].append(_grades(ranked, displayed, in_corpus))
            for name, added in {
                "page_vs_page": set(displayed) - set(resolve(row["arms"]["bm25"]["delivered"])),
                "page_vs_full_pool": set(displayed) - set(lexical),
                "full_pool_vs_full_pool": set(ranked) - set(lexical),
            }.items():
                unique[(arm, name)].update((row["id"], doc) for doc in set(label).intersection(added))
            attempts[arm].append((receipt, grade))
    result = {}
    for arm in ARMS:
        items = attempts[arm]
        rank_stats = _statistics(grades[arm])
        result[arm] = {
            "executed": len(items), "eligible_questions": len(rows), "full": rank_stats,
            "within_corpus": _statistics(conditional[arm]),
            "empty_result_frequency": sum(not receipt["ranked"] for receipt, _ in items) / len(items) if items else None,
            "displayed_page_count": sum(bool(receipt["delivered"]) for receipt, _ in items),
            "warm_populated_page_latency": _times(receipt["seconds"] for receipt, _ in items if receipt["delivered"]),
            "warm_known_relevant_page_latency": _times(receipt["seconds"] for receipt, grade in items
                                                        if grade and grade["delivered_hit"]),
            "warm_full_completion_latency": _times(receipt["seconds"] for receipt, _ in items),
            "truncated_queries": sum(receipt["query_truncated"] for receipt, _ in items),
            "incremental_vs_bm25": {name: {"query_reference_pairs": len(unique[(arm, name)]),
                                          "distinct_references": len({doc for _, doc in unique[(arm, name)]})}
                                    for name in ("page_vs_page", "page_vs_full_pool", "full_pool_vs_full_pool")},
        }
    return {"coverage": dict(coverage), "arms": result}


def _paraphrases(rows, labels, crosswalk):
    originals = {row["id"]: row for row in rows if row["family"] == row["id"]}
    pairs = defaultdict(list)
    for row in rows:
        if row["family"] == row["id"]:
            continue
        other = originals[row["family"]]
        for arm in row["arms"].keys() & other["arms"].keys():
            originals_top, paraphrase_top = (set(_canonical(item["arms"][arm]["delivered"], crosswalk))
                                             for item in (other, row))
            known = labels[row["family"]]
            pairs[arm].append({"original": other["id"], "paraphrase": row["id"],
                               "delivered_jaccard": len(originals_top & paraphrase_top) /
                               len(originals_top | paraphrase_top) if originals_top | paraphrase_top else None,
                               "first_page_hit_in_both": bool(originals_top.intersection(known))
                               and bool(paraphrase_top.intersection(known))})
    return dict(pairs)


def score(args):
    if frozen.digest(args.observations) != args.seal:
        raise ValueError("Observations differ from the supplied retrieval seal.")
    data = frozen.read_json(args.observations)
    if not data.get("finished_at_utc") or data.get("cold_arm"):
        raise ValueError("Finish retrieval before opening judgments.")
    assets = args.assets.resolve()
    if _input_hashes(assets, data["include_official"]) != data["inputs_sha256"]:
        raise ValueError("Scoring inputs differ from sealed retrieval inputs.")
    if data["include_official"]:
        frozen._verify(assets, ["test-qrels.tsv"])
    _check_panel(data)
    labels = _labels(assets, data["include_official"])
    groups = defaultdict(list)
    for row in data["observations"]:
        if row["family"] == row["id"]:
            groups[row["panel"]].append(row)
            if row["panel"] == "exposed":
                groups[f"exposed/{row['domain']}"].append(row)
            if row["graph"]:
                groups["exposed/graph_available"].append(row)
    scores = {}
    for group, rows in groups.items():
        official = group == "official"
        available = set(data["corpus_ids"] if official else data["pmid_crosswalk"].values())
        scores[group] = _score_group(rows, labels, available, data["pmid_crosswalk"], official)
    report = {"dataset": "BEIR NFCorpus, fixed approved independent corpus",
              "scope": "Expanded exposed HSRE cross-domain coverage check plus the official nutrition retrieval test.",
              "label_description": {"exposed": "Nominated directly relevant PubMed references, grade 3 only",
                                    "official": "Published positive NFCorpus qrels. Positives measure relevance to nutrition queries."},
              "reformulations": {"exposed": "Existing independently curated exposure, population, comparator, outcomes and context fields.",
                                 "official": "Mechanical removal of generic question openings, articles, auxiliaries and terminal punctuation.",
                                 "graph": "Mechanically validated reviewed graphs, available on 12 exposed originals."},
              "timing": "Separate process-cold probes include integrity checks and model loading; OS cache state is uncontrolled.",
              "seals": {"retrieval": args.seal, "labels": {path.name: frozen.digest(path) for path in JUDGMENT_FILES}},
              "paraphrases": _paraphrases([row for row in data["observations"] if row["panel"] == "exposed"],
                                          labels, data["pmid_crosswalk"]),
              "metrics": scores, "retrieval": data}
    if data["include_official"]:
        report["reformulation_changes"] = {
            "official_with_fewer_words": sum(len(row["reformulation"].split()) < len(row["question"].split())
                                             for row in data["observations"] if row["panel"] == "official"),
        }
    if data["include_official"]:
        report["seals"]["labels"]["test-qrels.tsv"] = frozen.digest(assets / "test-qrels.tsv")
    cold = {}
    for path in args.cold_observations:
        probe = frozen.read_json(path)
        if (probe.get("inputs_sha256") != data["inputs_sha256"] or not probe["finished_at_utc"]
                or probe["cold_arm"] not in ARMS or probe["cold_arm"] in cold or len(probe["observations"]) != 1):
            raise ValueError("Cold probe does not match the main trial.")
        _check_panel(probe)
        arm = probe["cold_arm"]
        row, = probe["observations"]
        page = _canonical(row["arms"][arm]["delivered"], probe["pmid_crosswalk"])
        elapsed = probe["cold_elapsed_seconds"]
        cold[arm] = {"case": row["id"], "populated_page_seconds": elapsed if page else None,
                     "known_relevant_page_seconds": elapsed if set(page) & labels[row["family"]].keys() else None,
                     "completion_seconds": elapsed, "resources": probe["resources"], "seal_sha256": frozen.digest(path)}
    report["process_cold_probe"] = cold
    frozen.write_json(args.out, report)
    print(json.dumps({name: panel["coverage"] for name, panel in scores.items()}, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--include-official", action="store_true")
    run.add_argument("--cold-arm", choices=ARMS)
    run.set_defaults(action=collect)
    grade = commands.add_parser("score")
    grade.add_argument("--observations", required=True, type=Path)
    grade.add_argument("--seal", required=True)
    grade.add_argument("--cold-observations", nargs="*", default=(), type=Path)
    grade.set_defaults(action=score)
    for command in (run, grade):
        command.add_argument("--assets", required=True, type=Path)
        command.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
