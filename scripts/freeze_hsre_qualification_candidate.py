"""Freeze the selected isolated search policy before independent qualification."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import hsre_abstract_evidence, hsre_scientific_judging as judging
from scripts.eval_hsre_decoupled import _load_sealed, _read, _seal
from scripts.eval_literature_qualification import digest


RUNTIME_FILES = (
    "evolab/hsre_stabilized_search.py",
    "evolab/hsre_abstract_evidence.py",
    "evolab/hsre_scientific_judging.py",
    "evolab/hsre_scientific_ranking.py",
    "evolab/hsre_ranked_delivery.py",
    "evolab/hsre_independent_discovery.py",
    "evolab/hsre_direct_planning.py",
    "evolab/literature_discovery.py",
    "evolab/literature_budget_plan.py",
    "evolab/literature_search_plan.py",
    "evolab/literature_intent.py",
    "evolab/literature_first_page.py",
    "evolab/literature_four_query.py",
    "evolab/literature_adaptive.py",
    "evolab/literature_federation.py",
    "evolab/hsre_discovery.py",
    "evolab/pubmed_review.py",
    "evolab/ai_gateway.py",
    "evolab/data_policy.py",
    "evolab/egress.py",
    "scripts/eval_hsre_integrated_latency.py",
)
GATES = "evals/literature/hsre-qualification-preparation/gates.json"
RESULTS = Path("evals/literature/results")


def _code_hashes(paths):
    return {path: digest(ROOT / path) for path in paths}


def _evidence_reference(path):
    return {"path": path.resolve().relative_to(ROOT).as_posix(), "sha256": digest(path)}


def freeze(args):
    if args.out.exists():
        raise ValueError("Choose a new immutable qualification candidate path.")
    ranking = _read(args.ranking)
    latency = _load_sealed(args.latency)
    policy = latency["policy"]
    method = "cross_assisted" if policy["priority"] == "medcpt" else "deterministic_improved"
    if (ranking["profile"] != "ablation" or ranking["modes"] != [policy["evidence_mode"]]
            or latency["freeze_sha256"] != ranking["source_sha256"]["freeze"]
            or policy["cold_only"]):
        raise ValueError("The measured ranking policy and the cold/warm execution must agree.")
    if any(digest(ROOT / "evolab" / name) != checksum for name, checksum in latency["source_sha256"].items()):
        raise ValueError("The measured candidate implementation changed after timing.")
    observed = set(latency["cold"]["model_names"]) | set(latency["warm"]["model_names"])
    if len(observed) != 1:
        raise ValueError("A qualification candidate requires one observed OpenAI snapshot.")
    model = observed.pop()
    if not model.startswith("gpt-"):
        raise ValueError("The measured gateway did not return the expected OpenAI provider model.")
    files = list(RUNTIME_FILES)
    if policy["priority"] == "medcpt":
        files.extend(("scripts/eval_hsre_cross_encoder.py", "scripts/eval_hsre_cross_cpu.py"))
    protocol = args.protocol.resolve().relative_to(ROOT).as_posix()
    selected = ranking["methods"][method]["overall"]
    result = {
        "qualification_state": "prepared_awaiting_independent_curation_and_qualified_review",
        "policy": {
            **policy,
            "provider": "openai",
            "pinned_model": model,
            "queries_per_search": 4,
            "results_per_query": 100,
            "sources": ["PubMed"],
            "search_sort": "PubMed Best Match",
            "abstract_excerpt_chars": judging.EXCERPT_CHARS,
            "full_abstract_char_cap": hsre_abstract_evidence.MAX_FULL_ABSTRACT_CHARS,
            "scientific_batch_size": judging.BATCH_SIZE,
            "planning_output_tokens_per_call": 2048,
            "planning_provider_timeout_seconds": 25,
            "assessment_output_tokens_per_call": judging._MODES["pointwise"][2],
            "pointwise_provider_timeout_seconds": 30,
            "cross_encoder_prefix": 50 if policy["priority"] == "medcpt" else None,
            "preserve_full_candidate_pool": True,
            "progressive_early_page": True,
            "ranked_page_replaces_visible_page": False,
            "lexical_fallback": True,
            "graph_required_for_discovery": False,
        },
        "selection": {"method": method, "reason": args.reason, "development_questions": selected["questions"],
                      "development_first_page_hits": selected["known_page_hits"],
                      "development_pool_hits": selected["known_pool_hits"]},
        "sources_sha256": _code_hashes(files),
        "development_evidence": {"ranking": _evidence_reference(args.ranking),
                                 "latency": _evidence_reference(args.latency)},
        "independent_protocol": {"path": protocol, "sha256": digest(ROOT / protocol),
                                 "gates_path": GATES, "gates_sha256": digest(ROOT / GATES)},
        "acceptance_criteria": _read(ROOT / GATES),
        "qualification_inputs": None,
        "production_authorization": False,
    }
    _seal(args.out, result)


def verify(args):
    candidate = _load_sealed(args.candidate)
    expected = candidate["sources_sha256"]
    actual = _code_hashes(expected)
    if actual != expected:
        changed = [path for path in actual if actual[path] != expected[path]]
        raise ValueError("These frozen runtime files changed: " + ", ".join(changed))
    protocol = candidate["independent_protocol"]
    if digest(ROOT / protocol["path"]) != protocol["sha256"]:
        raise ValueError("Qualification protocol changed after the freeze.")
    if (digest(ROOT / protocol["gates_path"]) != protocol["gates_sha256"]
            or _read(ROOT / protocol["gates_path"]) != candidate["acceptance_criteria"]):
        raise ValueError("Qualification acceptance criteria changed after the freeze.")
    for name, evidence in candidate["development_evidence"].items():
        path = Path(evidence["path"])
        artifact = args.results_dir / path.relative_to(RESULTS) if args.results_dir else ROOT / path
        if not artifact.is_file():
            raise ValueError(f"The frozen development {name} receipt is missing. Pass its archive with --results-dir.")
        if digest(artifact) != evidence["sha256"]:
            raise ValueError(f"The frozen development {name} evidence changed.")
    print(json.dumps({"runtime_files": len(expected), "policy": candidate["policy"],
                      "qualification_state": candidate["qualification_state"]}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    build = commands.add_parser("freeze")
    for name in ("ranking", "latency", "protocol", "out"):
        build.add_argument(f"--{name}", type=Path, required=True)
    build.add_argument("--reason", required=True)
    build.set_defaults(action=freeze)
    check = commands.add_parser("verify")
    check.add_argument("--candidate", required=True, type=Path)
    check.add_argument("--results-dir", type=Path, help="directory containing the archived development receipts")
    check.set_defaults(action=verify)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
