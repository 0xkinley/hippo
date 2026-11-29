"""Score question interpretation without running literature search or screening."""

import argparse
from collections import Counter
from decimal import Decimal
import hashlib
import json
from itertools import combinations
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import literature_intent


DATA = ROOT / "evals/literature/interpretation"
ROLES = {"population": ("population", "population"), "exposure": ("exposure", "exposure"),
         "comparison": ("comparator", "intervention"), "outcomes": ("outcome", "measurement"),
         "species": ("species", "organism"), "strain": ("strain", "attribute"), "sex": ("sex", "attribute")}
NUMBERS = dict(zip("one two three four five six seven eight nine ten eleven twelve".split(), range(1, 13)))
VALUE = r"\d+(?:\.\d+)?|" + "|".join(NUMBERS)
CONSTRAINT = re.compile(
    rf"(?:(?P<cue>at least|at most|no more than|more than|less than|within|by|over|during|for|at)\s+)?"
    rf"(?P<value>{VALUE})[- ](?P<unit>minutes?|hours?|days?|weeks?|months?|years?|ppb|kPa)\b"
    r"(?:\s+(?:after|of|from)\s+(?P<anchor>surgery|baseline))?", re.I)
OPERATORS = {"at least": "gte", "at most": "lte", "no more than": "lte", "more than": "gt", "less than": "lt",
             "within": "within", "by": "within", "over": "duration", "during": "duration", "for": "duration"}
UNITS = {"minute": ("hour", Decimal(1) / 60), "hour": ("hour", 1), "day": ("hour", 24), "week": ("hour", 168),
         "month": ("month", 1), "year": ("month", 12)}


def normalized(value):
    words = re.findall(r"[^\W_]+", value.casefold())
    if words and words[0] in {"a", "an", "the"}:
        words = words[1:]
    return " ".join(words)


def contains(text, expression):
    return bool(expression) and f" {expression} " in f" {text} "


def constraint_rows(value, target, kind):
    rows = []
    for match in CONSTRAINT.finditer(value):
        number, unit = match["value"].casefold(), match["unit"].casefold().rstrip("s")
        operator = OPERATORS.get((match["cue"] or "").casefold(), "eq")
        actual_kind = "numeric" if unit not in UNITS or value[match.end():].startswith("-old") else kind
        rows.append({"target": target, "kind": actual_kind, "operator": operator,
                     "value": float(NUMBERS.get(number, number)), "unit": unit, "evidence": match[0],
                     **({"anchor": match["anchor"]} if match["anchor"] else {})})
    return rows


def project_fields(question):
    """Project the shipped deterministic fields to atomic form without using gold entities."""
    intent = literature_intent.interpret(question)
    fields = intent["fields"]
    nodes, edges, bounds = [], [], []
    record = {"entities": nodes, "relations": edges, "constraints": bounds, "uncertainties": intent["uncertainties"]}
    for field, (role, kind) in ROLES.items():
        if role == "exposure" and fields.get("comparison"):
            role = kind = "intervention"
        value = fields.get(field) or ""
        for index, label in enumerate(re.split(r"\s+(?:AND|OR)\s+", value), 1):
            if not label:
                continue
            identifier = f"{field}:{index}"
            evidence = [label] if label.casefold() in question.casefold() else []
            nodes.append({"id": identifier, "label": label, "type": kind, "roles": [role], "evidence": evidence})
            bounds.extend(constraint_rows(label, identifier, "temporal"))
    named = {node["roles"][0]: node["id"] for node in nodes}
    if "intervention" in named and "comparator" in named:
        edges.append({"subject": named["intervention"], "predicate": "compares_with", "object": named["comparator"]})
    for node in nodes:
        if "outcome" in node["roles"]:
            upstream = named.get("intervention") or named.get("exposure")
            if upstream:
                edges.append({"subject": upstream, "predicate": "evaluates", "object": node["id"]})
    outcomes = [node["id"] for node in nodes if "outcome" in node["roles"]]
    bounds.extend(constraint_rows(fields.get("time_frame") or "", outcomes[0] if len(outcomes) == 1 else None, "temporal"))
    return record


def terminology_probe(question, descriptors):
    """Find literal grounded terminology. Vocabulary entries cannot define research roles."""
    candidates = []
    for descriptor in descriptors:
        for trigger in descriptor["triggers"]:
            match = re.search(rf"(?<!\w){re.escape(trigger)}(?!\w)", question, flags=re.I)
            if match:
                candidates.append({"id": descriptor["mesh"], "label": descriptor["label"], "type": "unknown",
                                   "roles": [], "evidence": [match[0]], "mesh": descriptor["mesh"],
                                   "mapping_relation": descriptor.get("relation", "equivalent")})
                break
    return {"entities": candidates, "relations": [], "constraints": [], "uncertainties": []}


def blend(fields, vocabulary):
    seen = {normalized(node["label"]) for node in fields["entities"]}
    additions = [entity for entity in vocabulary["entities"] if normalized(entity["label"]) not in seen]
    return {**fields, "entities": fields["entities"] + additions}


def ratios(counters):
    tp, fp, fn = (counters.get(key, 0) for key in ("tp", "fp", "fn"))
    return {"tp": tp, "fp": fp, "fn": fn, "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None, "f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None}


def compare(observed, expected):
    return Counter(tp=len(observed & expected), fp=len(observed - expected), fn=len(expected - observed))


def relations(graph, keys, comparison_arms):
    def key(reference):
        return keys.get(reference, "?" + reference)

    edges = set()
    for edge in graph["relations"]:
        subject, target = key(edge["subject"]), key(edge["object"])
        predicate = edge["predicate"]
        if predicate == "compares_with":
            subject, target = sorted((subject, target))
        elif predicate == "evaluates" and subject in comparison_arms:
            subject = "comparison:" + "+".join(sorted(comparison_arms))
        edges.add((subject, predicate, target, key(edge["via"]) if edge.get("via") else None))
    return edges


def constraint_keys(graph, keys, kind, attachment=True):
    def convert(value, factor):
        return Decimal(str(value)) * factor if type(value) in (int, float) else value

    output = set()
    for item in graph["constraints"]:
        if item["kind"] != kind:
            continue
        unit = item["unit"].casefold().rstrip("s")
        unit, factor = UNITS.get(unit, (unit, 1))
        key = (item["operator"], convert(item.get("value"), factor), convert(item.get("max"), factor), unit)
        if attachment:
            target = item.get("target")
            key += (keys.get(target, "?" + str(target)), normalized(item.get("anchor") or ""))
        output.add(key)
    return output


def score_form(question, predicted, gold):
    expected = {item["id"]: item for item in gold["entities"]}
    aliases = {key: {normalized(label) for label in [item["label"], *item["aliases"]]}
               for key, item in expected.items()}
    predicted_labels = {item["id"]: normalized(item["label"]) for item in predicted["entities"]}
    alignment = {key: next((ident for ident, equivalences in aliases.items() if label in equivalences),
                           "?" + key) for key, label in predicted_labels.items()}
    gold_ids = {key: key for key in expected}
    role_labels = {(key, role) for key, entity in expected.items() for role in entity["roles"]}
    observed_roles = {(alignment[item["id"]], role) for item in predicted["entities"] for role in item["roles"]}
    gold_arms = {key for key, role in role_labels if role in {"intervention", "comparator"}} if any(
        role == "comparator" for _, role in role_labels
    ) else set()
    categories = {
        "entities": compare(set(alignment.values()), set(expected)),
        "types": compare({(alignment[node["id"]], node["type"]) for node in predicted["entities"]},
                         {(key, node["type"]) for key, node in expected.items()}),
        "roles": compare(observed_roles, role_labels),
        "relations": compare(relations(predicted, alignment, gold_arms), relations(gold, gold_ids, gold_arms)),
    }
    for kind in ("temporal", "numeric"):
        for attachment in (True, False):
            name = kind if attachment else kind + "_values"
            categories[name] = compare(constraint_keys(predicted, alignment, kind, attachment),
                                       constraint_keys(gold, gold_ids, kind, attachment))
    question_words = normalized(question)
    missed_mention = []
    output_words = [normalized(text) for item in predicted["entities"] for text in [item["label"], *item["evidence"]]]
    for key, item in expected.items():
        if not any(contains(output, term) for output in output_words for term in aliases[key]) and not all(
            any(contains(output, normalized(span)) for output in output_words) for span in item["evidence"]
        ):
            missed_mention.append(key)
    uncited = [item["id"] for item in predicted["entities"] if not item["evidence"] or not all(
        span.casefold() in question.casefold() for span in item["evidence"]
    )]
    unsupported = [item["id"] for item in predicted["entities"] if alignment[item["id"]].startswith("?")
                   and not contains(question_words, predicted_labels[item["id"]]) and item["id"] in uncited]
    expected_endpoints = {key for key, role in role_labels if role == "outcome"}
    output_endpoints = {key for key, role in observed_roles if role == "outcome"}
    interventions = {key for key, role in observed_roles if role == "intervention"}
    comparators = {key for key, role in observed_roles if role == "comparator"}
    separated_arms = bool(interventions and comparators and not interventions & comparators
                          and (interventions | comparators) == gold_arms)
    retained = {(normalized(expected[key]["label"]), "arm" if key in gold_arms else role)
                for key, role in observed_roles & role_labels}
    compatible = all(stats["fn"] == 0 and stats["fp"] == 0 for name, stats in categories.items()
                     if name in {"entities", "types", "roles", "relations", "numeric", "temporal"})
    return {"counts": categories, "entities_with_lexical_trace": len(expected) - len(missed_mention),
            "uncited_entity_ids": uncited, "unsupported_entity_flags": unsupported,
            "comparison_separated": separated_arms if gold_arms else None,
            "outcomes_separated": output_endpoints == expected_endpoints if expected_endpoints else None,
            "whole_question_fidelity": compatible and not uncited and not unsupported and (
                not gold["uncertainties"] or bool(predicted["uncertainties"])),
            "uncertainty_recorded": bool(predicted["uncertainties"]) if gold["uncertainties"] else None,
            "retained_roles": sorted(retained), "expected_roles": sorted(
                (normalized(expected[key]["label"]), "arm" if key in gold_arms else role) for key, role in role_labels)}


def summary(questions, results):
    scores = list(results.values())
    if not scores:
        return {}
    totals = {name: ratios(sum((score["counts"][name] for score in scores), Counter())) for name in scores[0]["counts"]}
    totals["forms"] = len(scores)
    totals["entity_mention_traces"] = sum(score["entities_with_lexical_trace"] for score in scores)
    totals["uncited_entities"] = sum(len(score["uncited_entity_ids"]) for score in scores)
    totals["unsupported_entity_flags"] = sum(len(score["unsupported_entity_flags"]) for score in scores)
    totals["complete_meaning_forms"] = sum(score["whole_question_fidelity"] for score in scores)
    for key in ("comparison_separated", "outcomes_separated", "uncertainty_recorded"):
        applicable = [score[key] for score in scores if score[key] is not None]
        totals[key] = {"passed": sum(applicable), "applicable": len(applicable)}
    pairs = []
    for a, b in combinations(results, 2):
        if questions[a]["family_id"] != questions[b]["family_id"]:
            continue
        left, right = (set(map(tuple, results[key]["retained_roles"])) for key in (a, b))
        common_gold = set(map(tuple, results[a]["expected_roles"])) & set(map(tuple, results[b]["expected_roles"]))
        pairs.append({"forms": [a, b], "roles_retained_in_both": len(left & right), "comparable_gold_roles": len(common_gold),
                      "jaccard": len(left & right) / len(left | right) if left or right else None})
    totals["paraphrases"] = pairs
    return totals


def read_json(path):
    return json.loads(path.read_text())


def validate_graph(graph, question, *, judgments=False):
    nodes = graph["entities"]
    identifiers = {node["id"] for node in nodes}
    if len(identifiers) != len(nodes):
        raise ValueError(f"Duplicate entity ID in {graph['id']}.")
    for relation in graph["relations"]:
        mentions = {relation["subject"], relation["object"]}
        if relation.get("via"):
            mentions.add(relation["via"])
        if not mentions <= identifiers:
            raise ValueError(f"Relation mentions an unknown entity in {graph['id']}.")
    if any(bound.get("target") not in identifiers for bound in graph["constraints"]):
        raise ValueError(f"Constraint targets an unknown entity in {graph['id']}.")
    if judgments:
        spans = [span for node in nodes for span in node["evidence"]]
        spans += [bound["evidence"] for bound in graph["constraints"]]
        if any(not span or span not in question for span in spans):
            raise ValueError(f"Judgment source span is unsupported in {graph['id']}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--llm-predictions", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    questions = {r["id"]: r for r in read_json(DATA / "questions.json")}
    judgments = {r["id"]: r for r in read_json(DATA / "judgments.json")}
    if questions.keys() != judgments.keys():
        raise ValueError("Question IDs must match the separate judgments.")
    for identifier, graph in judgments.items():
        validate_graph(graph, questions[identifier]["question"], judgments=True)
    descriptors = read_json(DATA / "mesh-probe.json")
    methods = {"deterministic": {}, "terminology_probe": {}, "field_terminology_hybrid": {}}
    for identifier, item in questions.items():
        fields = project_fields(item["question"])
        vocabulary = terminology_probe(item["question"], descriptors)
        methods["deterministic"][identifier] = fields
        methods["terminology_probe"][identifier] = vocabulary
        methods["field_terminology_hybrid"][identifier] = blend(fields, vocabulary)
    if args.llm_predictions:
        llm = read_json(args.llm_predictions)
        if not llm or len({row["id"] for row in llm}) != len(llm) or any(row["id"] not in questions for row in llm):
            raise ValueError("Each structured prediction must name a distinct benchmark ID.")
        for graph in llm:
            validate_graph(graph, questions[graph["id"]]["question"])
        methods["structured_llm"] = {r["id"]: r for r in llm}
    results = {name: {identifier: score_form(questions[identifier]["question"], graph, judgments[identifier])
                      for identifier, graph in predictions.items()} for name, predictions in methods.items()}
    if "structured_llm" in results and results["structured_llm"].keys() != questions.keys():
        matched = set(results["structured_llm"])
        results.update({name + "_matched": {k: v for k, v in rows.items() if k in matched}
                        for name, rows in list(results.items()) if name != "structured_llm"})
    files = {name: DATA / name for name in ("questions.json", "judgments.json", "mesh-probe.json", "annotation-contract.md")}
    files["frozen_interpreter"] = Path(literature_intent.__file__)
    if args.llm_predictions:
        files["llm_predictions"] = args.llm_predictions
    args.out.write_text(json.dumps({"dataset": "Interpretation only, distinct from retrieval qualification",
                                   "digests": {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in files.items()},
                                   "summary": {name: summary(questions, rows) for name, rows in results.items()},
                                   "surgery": {name: summary(questions, {k: v for k, v in rows.items()
                                                                           if questions[k]["domain"] == "surgery"})
                                               for name, rows in results.items()},
                                   "predictions": methods, "scores": results}, indent=2) + "\n")


if __name__ == "__main__":
    main()
