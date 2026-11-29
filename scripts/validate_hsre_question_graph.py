"""Check structure, references, and source grounding for isolated HSRE graph evaluations."""

import argparse
from functools import lru_cache
import json
from math import isfinite
from pathlib import Path


SCHEMA = (Path(__file__).resolve().parents[1] / "evals" / "literature" / "interpretation"
          / "scientific-question.schema.json")
_OUTCOME_PREDICATES = {"affects", "associated_with", "evaluates", "mediates"}
_PRIMARY_ARM_ROLES = {"intervention", "exposure", "measurement_method"}
_TEMPORAL_OPERATORS = {"within", "duration", "season", "before", "after", "same_admission"}


@lru_cache(maxsize=1)
def _schema_validator():
    from jsonschema import Draft202012Validator

    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _schema_check(graph):
    error = next(_schema_validator().iter_errors(graph), None)
    if error:
        path = "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in error.absolute_path)
        raise ValueError(f"graph{path}: {error.message}")


def _grounding(wording, spans, path):
    for index, span in enumerate(spans):
        start, end, source = span["start"], span["end"], span["text"]
        if start >= end or end > len(wording) or not source.strip() or wording[start:end] != source:
            raise ValueError(f"{path}.grounding[{index}]: expected an exact nonempty slice of the original wording")


def _ranges(spans):
    return {(span["start"], span["end"]) for span in spans}


def _overlaps(left, right):
    return any(a < d and c < b for a, b in left for c, d in right)


def _covers(outer, inner):
    return any(a <= c and d <= b for a, b in outer for c, d in inner)


def _check_comparison(relation, endpoints, frame_roles):
    left, right = endpoints[relation["subject"]], endpoints[relation["object"]]
    path = f"relations.{relation['id']}"
    if " ".join(left["label"].casefold().split()) == " ".join(right["label"].casefold().split()):
        raise ValueError(f"{path}: both comparison arms have the same label")
    if _ranges(left["grounding"]) == _ranges(right["grounding"]):
        raise ValueError(f"{path}: both comparison arms use the same source spans")
    left_roles, right_roles = frame_roles[left["id"]], frame_roles[right["id"]]
    if "comparator" in left_roles | right_roles and not (
        ("comparator" in left_roles and right_roles & _PRIMARY_ARM_ROLES)
        or ("comparator" in right_roles and left_roles & _PRIMARY_ARM_ROLES)
    ):
        raise ValueError(f"{path}: the compared entities do not connect a comparator to a primary arm")


def _check_frame(frame, entities, relations):
    path = f"frames.{frame['id']}"
    roles = {}
    for binding in frame["role_bindings"]:
        identifier, role = binding["entity_id"], binding["role"]
        if identifier not in entities:
            raise ValueError(f"{path}: unknown role entity {identifier!r}")
        roles.setdefault(identifier, set()).add(role)
    if any({"intervention", "comparator"} <= assigned for assigned in roles.values()):
        raise ValueError(f"{path}: an entity occupies both the intervention and comparator roles")
    scoped = set(frame.get("relations", []))
    for identifier in sorted(scoped):
        if identifier not in relations:
            raise ValueError(f"{path}: unknown relation {identifier!r}")
        relation = relations[identifier]
        arguments = {relation[key] for key in ("subject", "object", "via") if key in relation}
        if not arguments <= roles.keys():
            raise ValueError(f"{path}: relation {identifier!r} has an argument without a role in that frame")
        if relation["predicate"] == "compares_with":
            _check_comparison(relation, entities, roles)
        if relation["predicate"] == "uses_reference_standard" and "reference_standard" not in roles[relation["object"]]:
            raise ValueError(f"{path}: relation {identifier!r} does not point to a reference-standard role")
    return scoped, {identifier for identifier, assigned in roles.items() if "outcome" in assigned}


def _check_outcome_attachment(constraint, entities, relations, outcomes):
    target = constraint["target"]
    if constraint["kind"] != "temporal" or target not in outcomes:
        return
    bound = _ranges(constraint["grounding"])
    evidence = {identifier: _ranges(entities[identifier]["grounding"]) for identifier in outcomes}
    supported = {identifier for identifier, spans in evidence.items() if _overlaps(spans, bound)}
    for relation in relations.values():
        endpoint = relation["object"]
        if relation["predicate"] in _OUTCOME_PREDICATES and endpoint in evidence:
            for span in _ranges(relation["grounding"]):
                if not _covers({span}, bound):
                    continue
                named_outcomes = {identifier for identifier, spans in evidence.items() if _covers({span}, spans)}
                if named_outcomes == {endpoint}:
                    supported.add(endpoint)
    # A single explicitly supported endpoint localizes swapped attachments. Shared or
    # indistinct clauses need scientific adjudication and do not trigger this assertion.
    if len(supported) == 1 and target not in supported:
        raise ValueError(f"constraints.{constraint['id']}: source supports endpoint {next(iter(supported))!r}, "
                         f"while the constraint targets {target!r}")


def _check_constraint(constraint, attachable, entities, relations, outcomes):
    path = f"constraints.{constraint['id']}"
    for key in ("target", "anchor"):
        if key in constraint and constraint[key] not in attachable:
            raise ValueError(f"{path}: unknown constraint {key} {constraint[key]!r}")
    operator = constraint["operator"]
    if constraint["kind"] == "numeric" and (operator in _TEMPORAL_OPERATORS or not constraint["unit"].strip()):
        raise ValueError(f"{path}: numeric constraints need a unit and a numeric operator")
    for key in ("value", "max"):
        value = constraint.get(key)
        if isinstance(value, float) and not isfinite(value):
            raise ValueError(f"{path}: {key} must be finite")
    if operator == "range":
        if not constraint["unit"].strip() or constraint["value"] > constraint["max"]:
            raise ValueError(f"{path}: a range needs a unit and ordered bounds")
    elif "max" in constraint:
        raise ValueError(f"{path}: max is only valid for a range")
    _check_outcome_attachment(constraint, entities, relations, outcomes)


def validate_graph(graph, *, expected_wording=None):
    """Return the input graph if its integrity checks pass; raise ValueError otherwise.

    Structural consistency and verbatim provenance do not establish scientific correctness.
    """
    _schema_check(graph)
    wording = graph["original_wording"]
    if not wording.strip() or (expected_wording is not None and wording != expected_wording):
        raise ValueError("original_wording: expected the nonempty original question verbatim")
    identifiers = set()
    for collection in ("entities", "relations", "constraints", "frames", "uncertainties"):
        for index, item in enumerate(graph[collection]):
            path = f"{collection}[{index}]"
            if "id" in item:
                identifier = item["id"]
                if not identifier.strip() or identifier in identifiers:
                    raise ValueError(f"{path}: duplicate or blank ID {identifier!r}")
                identifiers.add(identifier)
            if "grounding" in item:
                _grounding(wording, item["grounding"], path)

    entities = {entity["id"]: entity for entity in graph["entities"]}
    relations = {relation["id"]: relation for relation in graph["relations"]}
    for identifier, relation in relations.items():
        arguments = {relation[key] for key in ("subject", "object", "via") if key in relation}
        if not arguments <= entities.keys():
            raise ValueError(f"relations.{identifier}: unknown entity argument")
        if relation["predicate"] == "compares_with" and relation["subject"] == relation["object"]:
            raise ValueError(f"relations.{identifier}: comparison needs distinct entities")

    scoped_relations = set()
    outcomes = set()
    for frame in graph["frames"]:
        scoped, endpoints = _check_frame(frame, entities, relations)
        scoped_relations.update(scoped)
        outcomes.update(endpoints)
    if unscoped := relations.keys() - scoped_relations:
        raise ValueError(f"relations: missing frame scope for {', '.join(sorted(unscoped))}")

    attachable = entities.keys() | relations.keys()
    for constraint in graph["constraints"]:
        _check_constraint(constraint, attachable, entities, relations, outcomes)
    for index, uncertainty in enumerate(graph["uncertainties"]):
        if not set(uncertainty.get("targets", [])) <= identifiers:
            raise ValueError(f"uncertainties[{index}]: unknown uncertainty target")
    if not graph["uncertainties"] and any(node["status"] == "unresolved"
                                           for node in (*entities.values(), *relations.values())):
        raise ValueError("uncertainties: explain unresolved entities or relationships")
    return graph


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="+")
    paths = parser.parse_args().files
    count = 0
    for path in paths:
        content = json.loads(path.read_text(encoding="utf-8"))
        rows = content if isinstance(content, list) else [content]
        for index, row in enumerate(rows):
            try:
                if isinstance(row, dict) and "graph" in row:
                    validate_graph(row["graph"], expected_wording=row.get("question"))
                else:
                    validate_graph(row)
            except ValueError as error:
                parser.exit(1, f"{path}[{index}]: {error}\n")
            count += 1
    print(f"Validated {count} graphs across {len(paths)} files.")


if __name__ == "__main__":
    main()
