"""Collect and score a cold, isolated HSRE diagnostic in separate steps."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from functools import partial
import json
from pathlib import Path
from statistics import mean, median
import sys
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, hsre_discovery, hsre_graph_generation
from evolab.storage import write_json
from scripts.eval_hsre_graph_compilers import load_reviewed
from scripts.eval_literature_qualification import digest, frozen_manifest, times
from scripts.eval_literature_retrieval import metrics
from scripts.validate_hsre_question_graph import validate_graph


PROVIDERS = ("PubMed", "Europe PMC", "Citations", "Dense")
QUESTION_KEYS = {"id", "domain", "question"}
ABSTRACT_KEYS = {"abstract", "abstracts", "abstracttext", "abstract_text"}


def _load_questions(path):
    questions = json.loads(path.read_bytes())
    if not isinstance(questions, list) or not questions:
        raise ValueError("Questions must be a nonempty list.")
    if any(not isinstance(row, dict) or set(row) != QUESTION_KEYS
           or any(not isinstance(value, str) or not value.strip() for value in row.values()) for row in questions):
        raise ValueError("Each question must carry only its ID, domain, and original wording.")
    if len({row["id"] for row in questions}) != len(questions):
        raise ValueError("Questions must have distinct IDs.")
    return questions


def _identity(args, profile):
    return {"freeze_sha256": digest(args.freeze), "questions_sha256": digest(args.questions),
            "graphs_sha256": digest(args.graphs) if args.graphs else None,
            "profile": profile, "with_sources": args.with_sources}


def collect(args, *, interpret=None, term_resolver=None, dense=None):
    """Read only question fixtures before sealing provider observations.

    Custom components are Python dependencies of a named profile. Their code and
    data must be part of that profile's freeze. Rule and reviewed profiles use
    the built-in paths and reject a custom interpreter.
    """
    profile = args.profile or ("reviewed" if args.graphs else "rules")
    if (profile == "reviewed") != bool(args.graphs):
        raise ValueError("Only the reviewed profile accepts a reviewed graph fixture.")
    if profile == "rules":
        if interpret is not None:
            raise ValueError("The rules profile uses the frozen rule generator.")
        interpret = partial(hsre_graph_generation.generate_rule_graph, validate=validate_graph)
    elif profile == "reviewed":
        if interpret is not None:
            raise ValueError("The reviewed profile uses the supplied graph fixture.")
    elif interpret is None:
        raise ValueError("A custom question-only profile needs its frozen interpreter.")
    freeze = frozen_manifest(args.freeze)
    identity = _identity(args, profile)
    if any(identity[key] != freeze.get(key) for key in ("questions_sha256", "graphs_sha256")):
        raise ValueError("Question or graph fixture differs from the freeze manifest.")
    for key in ("profile", "with_sources"):
        if key in freeze and identity[key] != freeze[key]:
            raise ValueError(f"Run configuration differs from frozen {key}.")
    if (profile not in {"reviewed", "rules"} or term_resolver is not None or dense is not None) and not all(
            key in freeze for key in ("profile", "with_sources")):
        raise ValueError("Custom components require an explicitly frozen run configuration.")

    questions = _load_questions(args.questions)
    rows = load_reviewed(args.questions, args.graphs) if args.graphs else [(row, None) for row in questions]
    result = {**identity, "started_at_utc": datetime.now(timezone.utc).isoformat(), "observations": []}
    if args.out.exists():
        saved = json.loads(args.out.read_bytes())
        if saved.get("finished_at_utc") or any(saved.get(key) != value for key, value in identity.items()):
            raise ValueError("Only matching incomplete observations can be resumed.")
        result = saved
    finished = {row["id"] for row in result["observations"]}
    with tempfile.TemporaryDirectory(prefix="hsre-pipeline-eval-") as workspace, ai_gateway.scope(workspace):
        for question, graph in rows:
            if question["id"] in finished:
                continue
            start = perf_counter()
            early = {}

            def save_first_page(page):
                early.update(page, pipeline_elapsed_seconds=round(perf_counter() - start, 4))

            options = {"validate": validate_graph, "term_resolver": term_resolver, "dense": dense,
                       "europe": args.with_sources, "citations": args.with_sources, "on_first_page": save_first_page}
            if graph is None:
                answer = hsre_discovery.search_question(question["question"], interpret=interpret, **options)
            else:
                answer = hsre_discovery.search_graph(graph, **options)
            elapsed = round(perf_counter() - start, 4)
            result["observations"].append({"id": question["id"], "domain": question["domain"],
                                           "early_page": early or None, "elapsed_seconds": elapsed, "answer": answer})
            write_json(args.out, result)
            print(question["id"], f"results={len(answer['ranked_ids'])}", f"seconds={elapsed:.2f}", flush=True)
    frozen_manifest(args.freeze)
    if _identity(args, profile) != identity:
        raise ValueError("Frozen inputs changed during retrieval.")
    result["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    write_json(args.out, result)
    print("Sealed observations", digest(args.out), flush=True)


def _source_ids(answer):
    listed = {source["provider"]: source["ids"] for source in answer.get("source_lists", ())}
    return {key: listed.get(key, []) for key in PROVIDERS}


def _graded_row(row, label):
    answer = row["answer"]
    out = {"ranked": metrics(label, answer["ranked_ids"]),
           "unreranked": metrics(label, answer.get("unreranked_ids", [])),
           "early": metrics(label, (row.get("early_page") or {}).get("ids", [])),
           "sources": {}, "incremental_sources": {}}
    sources = _source_ids(answer)
    pubmed = set(sources["PubMed"])
    for name, ids in sources.items():
        out["sources"][name] = metrics(label, ids)
        if name != "PubMed":
            added = [identifier for identifier in ids if identifier not in pubmed]
            out["incremental_sources"][name] = {"candidate_ids_added_to_pubmed": len(added),
                                                "scores": metrics(label, added)}
    return out


def _counts(rows):
    return {
        "topics": len(rows),
        "hit_at_10": sum(bool(row["recall_at"].get("10")) for row in rows),
        "hit_at_100": sum(bool(row["recall_at"].get("100")) for row in rows),
        "hit_in_pool": sum(bool(row["recall"]) for row in rows),
        "direct_papers_in_pool": len({identifier for row in rows for identifier, rank
                                      in row["reference_ranks"].items() if rank is not None}),
        "macro_recall_at": {depth: mean(row["recall_at"][depth] for row in rows) for depth in ("10", "100")},
        "full_pool_macro_recall": mean(row["recall"] for row in rows),
    }


def _summaries(rows):
    if not rows:
        return {"topics": 0}
    answers = [row["answer"] for row in rows]
    early = [row.get("early_page") or {} for row in rows]
    sources = {name: _counts([row["scores"]["sources"][name] for row in rows]) for name in PROVIDERS}
    incremental = {}
    for name in PROVIDERS[1:]:
        entries = [row["scores"]["incremental_sources"][name] for row in rows]
        incremental[name] = {**_counts([entry["scores"] for entry in entries]),
                             "candidate_occurrences_added_to_pubmed": sum(
                                 entry["candidate_ids_added_to_pubmed"] for entry in entries)}
    return {
        **_counts([row["scores"]["ranked"] for row in rows]),
        "unreranked": _counts([row["scores"]["unreranked"] for row in rows]),
        "early_page": _counts([row["scores"]["early"] for row in rows]),
        "outcomes": Counter(answer["outcome"] for answer in answers),
        "graph_status": Counter(answer.get("interpretation", {}).get("status", "reviewed") for answer in answers),
        "early_metadata_status": Counter(page.get("page_status", "not_attempted") for page in early),
        "final_metadata_status": Counter(answer.get("page_status", "not_attempted") for answer in answers),
        "sources": sources, "incremental_to_pubmed": incremental,
        "source_status": {
            name: Counter((answer.get(field) or {}).get("status", "not_attempted") for answer in answers)
            for name, field in (("Europe PMC", "europe"), ("Citations", "citations"), ("Dense", "dense"))},
        "adaptive_reasons": Counter(answer.get("adaptive_reason", "not_attempted") for answer in answers),
        "early_graph_retrieval_latency": times(page.get("elapsed_seconds") for page in early),
        "early_end_to_end_latency": times(page.get("pipeline_elapsed_seconds") for page in early),
        "final_graph_retrieval_latency": times(answer.get("completion_seconds") for answer in answers),
        "final_end_to_end_latency": times(row["elapsed_seconds"] for row in rows),
        "pubmed_search_calls": sum(answer.get("pubmed_search_calls", 0) for answer in answers),
        "pubmed_query_failures": sum(query["status"] != "complete" for answer in answers
                                     for query in answer.get("pubmed_queries", ())),
        "per_topic_pubmed_search_calls": Counter(answer.get("pubmed_search_calls", 0) for answer in answers),
        "metadata_calls": sum(answer.get("metadata_calls", 0) for answer in answers),
        "supplemental_source_calls": {name: sum((answer.get(field) or {}).get("api_calls", 0) for answer in answers)
                                       for name, field in (("Europe PMC", "europe"), ("Citations", "citations"), ("Dense", "dense"))},
        "median_pool_size": median(len(answer["ranked_ids"]) for answer in answers),
    }


def _without_abstracts(value):
    if isinstance(value, list):
        return [_without_abstracts(item) for item in value]
    if not isinstance(value, dict):
        return value
    abstracts = [key for key in value if isinstance(key, str) and key.casefold() in ABSTRACT_KEYS]
    result = {key: _without_abstracts(item) for key, item in value.items() if key not in abstracts}
    if abstracts:
        result["abstract_available"] = any(value[key] for key in abstracts) or bool(result.get("abstract_available"))
    return result


def score(args):
    if digest(args.observations) != args.seal:
        raise ValueError("The observations do not match the retrieval seal.")
    result = json.loads(args.observations.read_bytes())
    rows = result.get("observations")
    if not result.get("finished_at_utc") or not rows:
        raise ValueError("Finish and seal a nonempty retrieval run before opening judgments.")
    labels = {}
    for path in args.judgments:
        for label in json.loads(path.read_bytes()):
            if label["id"] in labels:
                raise ValueError("Each judgment must have a distinct case ID.")
            labels[label["id"]] = label
    for row in rows:
        label = labels.get(row["id"])
        if label is None:
            raise ValueError(f"No judgment exists for topic {row['id']!r}.")
        row["scores"] = _graded_row(row, label)
        if not row["scores"]["ranked"]["direct_references"]:
            raise ValueError(f"Topic {row['id']!r} must have at least one direct reference for this diagnostic.")
    result["analysis"] = {
        "all": _summaries(rows), "surgery": _summaries([row for row in rows if row["domain"] == "surgery"]),
        "seal_sha256": args.seal, "judgment_sha256": {path.name: digest(path) for path in args.judgments},
    }
    write_json(args.out, _without_abstracts(result))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(required=True)
    run = actions.add_parser("run")
    run.add_argument("--questions", required=True, type=Path)
    run.add_argument("--graphs", type=Path)
    run.add_argument("--profile", choices=("reviewed", "rules"))
    run.add_argument("--freeze", required=True, type=Path)
    run.add_argument("--out", required=True, type=Path)
    run.add_argument("--with-sources", action="store_true", help="Also execute bounded Europe PMC and citation routes.")
    run.set_defaults(action=collect)
    grade = actions.add_parser("score")
    grade.add_argument("--observations", required=True, type=Path)
    grade.add_argument("--seal", required=True)
    grade.add_argument("--judgments", required=True, nargs="+", type=Path)
    grade.add_argument("--out", required=True, type=Path)
    grade.set_defaults(action=score)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
