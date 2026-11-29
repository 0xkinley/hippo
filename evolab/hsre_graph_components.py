"""Experimental construction and validation of source-grounded scientific graphs."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation
from math import isfinite
import re
from time import perf_counter
from unicodedata import category

from . import ai_gateway
from . import hsre_graph_generation as legacy


PURPOSE = legacy.PURPOSE
_POS = {"type": "integer", "minimum": 1}
_SPAN = legacy._object(first=_POS, last=_POS)
_SPANS = legacy._array(_SPAN, 8, 1)
_TARGET = legacy._object(kind=legacy._enum("entity relation"), index=_POS)


def _nullable(schema):
    return {"anyOf": [schema, {"type": "null"}]}


def _draft_field(collection, field):
    return legacy._SCHEMA["properties"][collection]["items"]["properties"][field]


_SCHEMA = legacy._object(
    entities=legacy._array(legacy._object(
        spans=_SPANS, type=_draft_field("entities", "type"),
        status=legacy._enum("explicit composed unresolved")), 40),
    frames=legacy._array(legacy._object(
        intent=_draft_field("frames", "intent"),
        roles=legacy._array(legacy._object(entity=_POS,
            role=legacy._BINDING["properties"]["role"]), 48)), 12),
    relations=legacy._array(legacy._object(
        frame=_POS, subject=_POS, object=_POS, via=_nullable(_POS),
        predicate=_draft_field("relations", "predicate"),
        direction=_draft_field("relations", "direction"), spans=_SPANS), 48),
    constraints=legacy._array(legacy._object(
        target=_TARGET, anchor=_nullable(_TARGET), kind=_draft_field("constraints", "kind"),
        operator=_draft_field("constraints", "operator"), spans=_SPANS,
        value=_nullable(_SPAN), maximum=_nullable(_SPAN), unit=_nullable(_SPAN)), 24),
    uncertainties=legacy._array(legacy._object(
        question={"type": "string", "minLength": 1, "maxLength": 500}, spans=_SPANS,
        entities=legacy._array(_POS, 40)), 16),
)

_INSTRUCTIONS = (
    "Extract the scientific meaning of the original research question. Use inclusive numbered source-token ranges "
    "for every span. Ranges may overlap between items. Select small, specific concept spans. Do not copy text or "
    "invent labels, terms or IDs. The code reconstructs literal labels. For a compound concept with a shared head, "
    "select its separate spans in label order and set status to composed. Distinguish the population, procedures, "
    "comparators, diagnostic reference standard, exposures, mediators, outcomes and other roles. Use each entity's "
    "1-based position in the entities array for every role, subject, object or mediator reference. Use each frame's "
    "1-based position for relation frame. Include each relation participant as a role in that frame. Attach numeric "
    "and temporal limits to the actual scientific entity or relationship they qualify, not a new node for the "
    "number, time, or unit. Use 1-based positions in the matching array for constraint targets or anchors. For a "
    "numeric value, maximum or unit select only the token range spelling it, contained within the constraint "
    "evidence spans. A numeric constraint needs a value and unit. An ordered range needs both values and a unit. "
    "Use null only for absent fields and for an unresolved value that cannot safely be represented. Mark vague "
    "concepts unresolved and describe ambiguity about meaning or attachment. Keep negation and time scope. Do not "
    "infer diagnoses, eligible studies, missing events, scientific outcomes, or effects. Return empty arrays "
    "where a category is absent."
)

_TOKEN = re.compile(r"\w+(?:[’']\w+)*|[^\w\s]")
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?")
_TEMPORAL_OPERATORS = {"within", "duration", "season", "before", "after", "same_admission"}
_EVENT_VALUES = {"before", "after", "same_admission"}
_PRIMARY_ARMS = {"intervention", "exposure", "measurement_method"}


class ComponentError(ValueError):
    """A local issue with a component and, if available, its failure path."""

    def __init__(self, reason, *, state="invalid", path=None):
        super().__init__(reason)
        self.reason = reason
        self.state = state
        self.path = path


def source_tokens(question):
    """Give each token an address and a verbatim, Unicode-aware code point slice."""
    tokens = []
    for match in _TOKEN.finditer(question):
        start, end = match.span()
        joins_previous = tokens and start == tokens[-1]["end"] and (
            category(match[0][0]).startswith("M") or
            category(tokens[-1]["text"][-1]).startswith("M") and match[0][0].isalnum())
        if joins_previous:
            tokens[-1]["end"] = end
            tokens[-1]["text"] = question[tokens[-1]["start"]:end]
        else:
            tokens.append({"index": len(tokens) + 1, "start": start, "end": end, "text": match[0]})
    return tokens


def _source_span(question, tokens, ref):
    first, last = ref["first"], ref["last"]
    if not 1 <= first <= last <= len(tokens):
        raise ComponentError("source_span_out_of_bounds")
    start = tokens[first - 1]["start"]
    end = tokens[last - 1]["end"]
    return {"start": start, "end": end, "text": question[start:end]}


def _source_spans(question, tokens, refs):
    distinct = {(ref["first"], ref["last"]): ref for ref in refs}
    return [_source_span(question, tokens, ref) for ref in distinct.values()]


def _covered(spans, part):
    return any(span["start"] <= part["start"] < part["end"] <= span["end"] for span in spans)


def _scalar(text):
    candidate = text.casefold().replace("−", "-")
    if _NUMBER.fullmatch(candidate):
        try:
            exact = Decimal(candidate)
            value = float(exact)
        except InvalidOperation as error:
            raise ComponentError("unsupported_number", state="unresolved") from error
        if isfinite(value) and (value or not exact):
            return int(exact) if exact == exact.to_integral_value() else value
    words = legacy._WORD_NUMBER.fullmatch(candidate)
    if words:
        if word := words["single"]:
            return legacy._NUMBER_WORDS[word]
        return legacy._TENS[words["tens"]] + legacy._NUMBER_WORDS.get(words["ones"], 0)
    raise ComponentError("unsupported_number", state="unresolved")


def _constraint_part(text, field, operator):
    if field == "unit" or field == "value" and operator == "season":
        return text
    try:
        return _scalar(text)
    except ComponentError:
        if field == "value" and operator in _EVENT_VALUES:
            return text
        raise


def _compile_bound(question, tokens, entry, evidence, entities, relations):
    bound = {"kind": entry["kind"], "operator": entry["operator"], "grounding": evidence}
    for field in ("target", "anchor"):
        if (ref := entry[field]) is not None:
            available = entities if ref["kind"] == "entity" else relations
            if ref["index"] not in available:
                raise ComponentError("constraint_dependency_unavailable", path=field)
            bound[field] = available[ref["index"]]["id"]
    numeric = entry["kind"] == "numeric"
    range_bound = entry["operator"] == "range"
    if numeric and entry["operator"] in _TEMPORAL_OPERATORS:
        raise ComponentError("unsupported_numeric_operator", path="operator")
    required = {"value", "unit"} if numeric or range_bound else set()
    if range_bound:
        required.add("maximum")
    for field, output in (("value", "value"), ("maximum", "max"), ("unit", "unit")):
        ref = entry[field]
        if ref is None:
            if field in required:
                raise ComponentError("required_constraint_part_unresolved", state="unresolved", path=field)
            continue
        span = _source_span(question, tokens, ref)
        if not _covered(evidence, span):
            raise ComponentError("constraint_part_outside_evidence", path=field)
        bound[output] = _constraint_part(span["text"], field, entry["operator"])
    if "max" in bound and not range_bound:
        raise ComponentError("upper_bound_without_range", path="maximum")
    if range_bound and bound["value"] > bound["max"]:
        raise ComponentError("unordered_range", path="maximum")
    return bound


def _graph(question, entities, frames, relations, constraints, uncertainties=()):
    return {"schema_version": "0.1", "original_wording": question,
            "entities": list(entities.values()), "frames": list(frames.values()),
            "relations": list(relations.values()), "constraints": list(constraints.values()),
            "uncertainties": list(uncertainties)}


def _record(kind, index, state, *, reason=None, item=None, ground=(), path=None):
    record = {"kind": kind, "index": index, "state": state}
    if reason:
        record["reason"] = reason
    if item and "id" in item:
        record["id"] = item["id"]
    if ground:
        record["grounding"] = ground
    if path:
        record["path"] = path
    return record


def _issue(kind, index, error, ground=()):
    return _record(kind, index, error.state, reason=error.reason, ground=ground, path=error.path)


def _compile_entities(question, tokens, drafts, components):
    entities = {}
    for index, draft in enumerate(drafts, 1):
        ground = []
        try:
            ground = _source_spans(question, tokens, draft["spans"])
            status = draft["status"]
            if status == "unresolved":
                raise ComponentError("concept_unspecified", state="unresolved")
            if status == "explicit" and len(ground) != 1:
                raise ComponentError("explicit_concept_needs_one_span")
            if status == "composed" and len(ground) == 1:
                # A single contiguous source span already has an exact literal label.
                status = "explicit"
            item = {"id": f"e{index}", "label": " ".join(span["text"] for span in ground),
                    "type": draft["type"], "status": status, "grounding": ground}
            entities[index] = item
            components.append(_record("entity", index, "verified", item=item, ground=ground))
        except ComponentError as error:
            components.append(_issue("entity", index, error, ground))
    return entities


def _compile_frames(drafts, entities, components):
    frames, roles = {}, {}
    for index, draft in enumerate(drafts, 1):
        bindings = defaultdict(set)
        for binding in draft["roles"]:
            number, role = binding["entity"], binding["role"]
            if number in entities:
                bindings[number].add(role)
            else:
                components.append(_record("binding", index, "invalid", reason="role_entity_unavailable",
                                          path=f"entities[{number}]"))
        for number in list(bindings):
            assigned = bindings[number]
            if {"intervention", "comparator"} <= assigned:
                assigned.difference_update(("intervention", "comparator"))
                components.append(_record("binding", index, "ambiguous", reason="conflicting_arm_roles",
                                          ground=entities[number]["grounding"], path=f"entities[{number}]"))
            if not assigned:
                del bindings[number]
        if not bindings:
            components.append(_record("frame", index, "unresolved", reason="frame_has_no_usable_roles"))
            continue
        frames[index] = {"id": f"f{index}", "intent": draft["intent"], "relations": [],
                         "role_bindings": [{"entity_id": entities[number]["id"], "role": role}
                                           for number, assigned in bindings.items() for role in sorted(assigned)]}
        roles[index] = bindings
        components.append(_record("frame", index, "verified", item=frames[index]))
    return frames, roles


def _check_compared_pair(left, right, left_roles, right_roles):
    left_ranges = {(span["start"], span["end"]) for span in left["grounding"]}
    right_ranges = {(span["start"], span["end"]) for span in right["grounding"]}
    if (" ".join(left["label"].casefold().split()) == " ".join(right["label"].casefold().split()) or
            left_ranges == right_ranges):
        raise ComponentError("comparison_arms_not_distinct")
    if not (("comparator" in left_roles and right_roles & _PRIMARY_ARMS) or
            ("comparator" in right_roles and left_roles & _PRIMARY_ARMS)):
        raise ComponentError("incompatible_comparison_roles")


def _compile_relations(question, tokens, drafts, entities, frames, roles, components):
    relations = {}
    for index, draft in enumerate(drafts, 1):
        ground = []
        try:
            ground = _source_spans(question, tokens, draft["spans"])
            frame, left, right = (draft[key] for key in ("frame", "subject", "object"))
            arguments = {key: draft[key] for key in ("subject", "object", "via") if draft[key] is not None}
            if not set(arguments.values()) <= entities.keys():
                raise ComponentError("relation_entity_unavailable")
            if frame not in frames or not set(arguments.values()) <= roles[frame].keys():
                raise ComponentError("relation_frame_role_unavailable")
            predicate = draft["predicate"]
            if predicate == "compares_with":
                _check_compared_pair(entities[left], entities[right], roles[frame][left], roles[frame][right])
            if predicate == "uses_reference_standard" and "reference_standard" not in roles[frame][right]:
                raise ComponentError("incompatible_reference_standard_role")
            item = {"id": f"r{index}", "predicate": predicate, "status": "explicit", "modality": "question",
                    "grounding": ground, **{key: entities[number]["id"] for key, number in arguments.items()}}
            if draft["direction"] is not None:
                item["direction"] = draft["direction"]
            relations[index] = item
            frames[frame]["relations"].append(item["id"])
            components.append(_record("relation", index, "verified", item=item, ground=ground))
        except ComponentError as error:
            components.append(_issue("relation", index, error, ground))
    return relations


def _error_path(error):
    path = str(error).split(":", 1)[0]
    return path if re.fullmatch(r"[A-Za-z0-9_.\[\]-]+", path) else None


def _compile_constraints(question, tokens, drafts, entities, frames, relations, validate, components, errors):
    constraints = {}
    for index, draft in enumerate(drafts, 1):
        ground = []
        try:
            ground = _source_spans(question, tokens, draft["spans"])
            item = {"id": f"c{index}", **_compile_bound(question, tokens, draft, ground, entities, relations)}
        except ComponentError as error:
            components.append(_issue("constraint", index, error, ground))
            continue
        trial = _graph(question, entities, frames, relations, {**constraints, index: item})
        try:
            validate(trial, expected_wording=question)
        except ValueError as error:
            path = _error_path(error)
            if errors is not None:
                errors.append({"stage": "native_constraint", "path": path, "message": str(error), "index": index})
            components.append(_record("constraint", index, "invalid", reason="native_constraint_rejected",
                                      ground=ground, path=path))
            continue
        constraints[index] = item
        components.append(_record("constraint", index, "verified", item=item, ground=ground))
    return constraints


def _compile_uncertainties(question, tokens, drafts, entities, components):
    uncertainties = []
    for index, draft in enumerate(drafts, 1):
        try:
            ground = _source_spans(question, tokens, draft["spans"])
        except ComponentError as error:
            components.append(_issue("uncertainty", index, error))
            continue
        text = draft["question"].strip()
        targets = list(dict.fromkeys(entities[number]["id"] for number in draft["entities"] if number in entities))
        if not text:
            components.append(_record("uncertainty", index, "invalid", reason="empty_uncertainty", ground=ground))
            continue
        uncertainties.append({"question": text, "grounding": ground, "targets": targets})
        components.append(_record("uncertainty", index, "ambiguous", reason="model_reported_uncertainty", ground=ground))
    return uncertainties


def _prune_unbound(entities, roles, components):
    bound = set().union(*(bindings.keys() for bindings in roles.values()))
    for record in components:
        if record["kind"] != "entity" or record["state"] != "verified":
            continue
        if record["index"] not in bound:
            record.update(state="unresolved", reason="concept_has_no_verified_role")
            del entities[record["index"]]


def compile_graph(question, draft, *, validate, allow_partial=True, diagnostics=None):
    """Build original text and native graph references from a checked model draft."""
    if not legacy._valid_question(question):
        return {"status": "rejected", "reason": "invalid_question", "method": "component_model"}
    try:
        draft = ai_gateway._validated(draft, _SCHEMA)
    except ai_gateway.InvalidAIOutput as error:
        _failure(diagnostics, "draft_schema", error, path=list(error.path), reason=error.reason)
        return {"status": "rejected", "reason": "invalid_output", "method": "component_model"}

    tokens = source_tokens(question)
    components = []
    errors = diagnostics.setdefault("errors", []) if diagnostics is not None else None
    entities = _compile_entities(question, tokens, draft["entities"], components)
    frames, roles = _compile_frames(draft["frames"], entities, components)
    _prune_unbound(entities, roles, components)
    relations = _compile_relations(question, tokens, draft["relations"], entities, frames, roles, components)
    constraints = _compile_constraints(question, tokens, draft["constraints"], entities, frames, relations,
                                       validate, components, errors)
    uncertainties = _compile_uncertainties(question, tokens, draft["uncertainties"], entities, components)
    unresolved = [record for record in components if record["state"] != "verified"]
    details = {"components": components, "unresolved_criteria": unresolved, "original_wording": question}
    declared_uncertainty = {"model_reported_uncertainty", "concept_unspecified"}
    if not allow_partial and any(record.get("reason") not in declared_uncertainty for record in unresolved):
        return {"status": "rejected", "reason": "atomic_validation_failed", "method": "component_model", **details}
    if not entities or not frames:
        return {"status": "rejected", "reason": "no_verified_concepts", "method": "component_model", **details}
    for record in unresolved:
        if record.get("reason") == "model_reported_uncertainty":
            continue
        uncertainties.append({"question": f"Review unresolved {record['kind']} {record['index']} ({record['reason']}).",
                              "grounding": record.get("grounding") or [
                                  {"start": 0, "end": len(question), "text": question}], "targets": []})
    graph = _graph(question, entities, frames, relations, constraints, uncertainties)
    result = legacy._finish(graph, _traced_validator(validate, diagnostics), "component_model")
    return {**result, **details}


def _failure(diagnostics, stage, error, **details):
    if diagnostics is not None:
        diagnostics.setdefault("errors", []).append({"stage": stage, "message": str(error), **details})


def _traced_validator(validate, diagnostics):
    def traced(graph, *, expected_wording):
        try:
            return validate(graph, expected_wording=expected_wording)
        except ValueError as error:
            _failure(diagnostics, "native_validator", error, path=_error_path(error))
            raise

    return traced


def _infer(question, *, schema, instructions, method, usage, send, diagnostics, extra=()):
    """Use the existing governed gateway. Diagnostic drafts are returned only to explicit callers."""
    started = perf_counter()
    capture = {} if diagnostics is not None else None
    try:
        draft, model = ai_gateway.complete(PURPOSE, [{"class": "user_text", "text": question}, *extra],
                                           schema=schema, instructions=instructions, send=send, usage=usage,
                                           max_output_tokens=4096, rejected=capture)
    except ai_gateway.GatewayRefused as error:
        _failure(diagnostics, "gateway", ValueError(error.rule))
        return None, {"status": "blocked", "reason": "provider_refused", "method": method}
    except ai_gateway.ProviderContentRefused as error:
        _failure(diagnostics, "provider_refusal", error)
        return None, {"status": "blocked", "reason": "provider_refused", "method": method}
    except (ai_gateway.ProviderUnavailable, OSError) as error:
        _failure(diagnostics, "provider_unavailable", ValueError("Provider unavailable"),
                 http_status=getattr(error, "status", None))
        return None, {"status": "unavailable", "reason": "provider_unavailable", "method": method}
    except ai_gateway.OutputTokenLimit as error:
        _failure(diagnostics, "output_truncation", error)
        return None, {"status": "rejected", "reason": "truncated_output", "method": method}
    except ai_gateway.InvalidAIOutput as error:
        _failure(diagnostics, "draft_schema", error, path=list(error.path), reason=error.reason)
        return None, {"status": "rejected", "reason": "invalid_output", "method": method}
    except ValueError as error:
        _failure(diagnostics, "response_parse", error)
        return None, {"status": "rejected", "reason": "invalid_output", "method": method}
    finally:
        if diagnostics is not None:
            diagnostics.update(capture, inference_seconds=round(perf_counter() - started, 6))
    if diagnostics is not None:
        diagnostics["draft"] = draft
    return draft, model


def generate(question, *, validate, usage=None, send=None, diagnostics=None, allow_partial=True):
    """Extract a graph and retain verified independent components.

    Pass diagnostics only for public benchmark fixtures. This module does not
    persist diagnostics or make additional calls to repair failed components.
    """
    if not legacy._valid_question(question):
        return {"status": "rejected", "reason": "invalid_question", "method": "component_model"}
    tokens = source_tokens(question)
    addresses = " ".join(f"{token['index']}:{token['text']}" for token in tokens)
    extra = ({"class": "user_text", "text": f"Numbered source tokens:\n{addresses}"},)
    draft, model = _infer(question, schema=_SCHEMA, instructions=_INSTRUCTIONS, method="component_model",
                          send=send, usage=usage, diagnostics=diagnostics, extra=extra)
    if draft is None:
        return model
    started = perf_counter()
    result = compile_graph(question, draft, validate=validate, allow_partial=allow_partial, diagnostics=diagnostics)
    if diagnostics is not None:
        diagnostics.update(validation_seconds=round(perf_counter() - started, 6),
                           component_issues=result.get("unresolved_criteria", []))
    return {**result, "model": model}


def _trace_legacy_grounding(question, draft, diagnostics):
    for collection in ("entities", "relations", "constraints", "uncertainties"):
        for index, entry in enumerate(draft[collection]):
            path = f"{collection}[{index}]"
            quotes = entry["grounding"]
            if collection == "entities" and not legacy._supported_label(entry, quotes):
                _failure(diagnostics, "grounding", ValueError("Entity label is unsupported by its grounding."),
                         path=f"{path}.label", reason="unsupported_label")
            if collection == "constraints" and not legacy._supported_constraint(entry, quotes):
                _failure(diagnostics, "grounding", ValueError("Constraint value or unit is unsupported by its grounding."),
                         path=path, reason="unsupported_constraint")
            for position, quote in enumerate(quotes):
                try:
                    legacy._span(question, quote)
                except ValueError as error:
                    reason = "ambiguous_quote" if quote.strip() and quote in question else "missing_or_empty_quote"
                    _failure(diagnostics, "grounding", error, path=f"{path}.grounding[{position}]", reason=reason)


def generate_legacy(question, *, validate, usage=None, send=None, diagnostics=None):
    """Run the unchanged legacy graph contract with public-fixture diagnostics."""
    if diagnostics is None or not legacy._valid_question(question):
        return legacy.generate_graph(question, validate=validate, usage=usage, send=send)
    draft, model = _infer(question, schema=legacy._SCHEMA, instructions=legacy._INSTRUCTIONS, method="model",
                          usage=usage, send=send, diagnostics=diagnostics)
    if draft is None:
        return model
    started = perf_counter()
    try:
        try:
            graph = legacy._native(question, draft)
        except ValueError:
            _trace_legacy_grounding(question, draft, diagnostics)
            return {"status": "rejected", "reason": "invalid_grounding", "method": "model"}
        return legacy._finish(graph, _traced_validator(validate, diagnostics), "model", model)
    finally:
        diagnostics["validation_seconds"] = round(perf_counter() - started, 6)
