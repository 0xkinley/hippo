"""Export the diagnostic subset of benchmark runs before temporary project workspaces close."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import math
from pathlib import Path
import re
from threading import RLock
from unittest.mock import patch

from evolab import ai_gateway, data_policy, lifecycle, storage, study_types
from evolab.agents import claims, runtime, tools, validation

WITHHELD = "[withheld]"
SLUG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,100}")
RECEIPT = re.compile(r"r[0-9]{1,5}")
# Complete publication accessions and bare PMIDs. Partial tokens, decimal
# fractions and hyphenated local identifiers must still reach the ordinary policy.
_DIAGNOSTIC_ID = re.compile(r"(?<![\w.+-])(?:(?:PMC|PPR)?[1-9]\d{0,8}|"
                            + data_policy._PUBLIC_TRIAL_REGISTRATION.pattern + r")(?![\w+-]|\.\d)", re.I)
STATUS = {"running", "done", "failed", "incomplete", "stopped", "interrupted", "error"}
METRICS = set(("signals canaries_clear detected_of_ten false_flags_on_twenty claims_checked expected detected false_high "
               "flagged sensitivities primary_unchanged framework pending_drafts expected_drafts clarifications fields_correct "
               "fields_scored complete_contrast planted wrong_cells caught false_verified arithmetic_and_calendar_match "
               "missing_inputs expected_verdict cited_findings protected verified_journals public_searches actual citation "
               "major_flaws_found lenses merged_issues core found recall yield_core_found "
               "overall_risk domains_correct domains_scored unavailable_unassessed "
               "core_found observed_risks risk_ok location_ok evidence_ok").split())
REASONS = {"budget_exhausted", "suite_error", "not_run"}
CLAIM_GOLD = Path(__file__).resolve().parents[1] / "evals/agents/claims.json"
_PUBLIC_FIXTURE = ContextVar("public_literature_fixture", default=None)


@contextmanager
def public_literature_fixture(project_id):
    """The scorer built this disposable project entirely from the public literature corpus."""
    token = _PUBLIC_FIXTURE.set(project_id)
    try:
        yield
    finally:
        _PUBLIC_FIXTURE.reset(token)


def _number(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else 0


class _Screen:
    def __init__(self, scope, category):
        self.category = category
        self.public_fixture = bool(scope and scope.project_id and scope.project_id == _PUBLIC_FIXTURE.get())
        self.released = set()
        self.public_ids = set()
        self.public_numbers = set()
        try:
            self.match = ai_gateway._protected_matcher(scope) if scope and scope.project_id else None
        except (ai_gateway.GatewayRefused, OSError):
            self.match = None
        try:
            self.search_match = ai_gateway._protected_matcher(scope, search=True) if scope and scope.project_id else None
        except (ai_gateway.GatewayRefused, OSError):
            self.search_match = None

    def scalar(self, value, field="", *, public_query=False, diagnostic=False):
        public_evidence = self.public_fixture or self.public_ids or self.public_numbers
        match = self.search_match if public_query or (diagnostic and public_evidence) else self.match
        if match is None:
            return WITHHELD
        # Structured rows cannot masquerade as a string-valued report field.
        if isinstance(value, str):
            if "\t" in value or re.search(r"[,|][^\n]*\n[^\n]*[,|]", value):
                return WITHHELD
            if value.lstrip().startswith(("{", "[")):
                try:
                    structured = json.loads(value)
                except (ValueError, RecursionError):
                    pass
                else:
                    if isinstance(structured, (dict, list)):
                        return WITHHELD
        try:
            data_policy.inspect_value(value, "public" if public_query else self.category, match, field=field)
        except data_policy.PolicyViolation as error:
            if not diagnostic or error.rule != "long_digits" or not self.public_ids or not isinstance(value, str):
                return WITHHELD
            # The original text has passed the credential, canary, email and phone
            # checks. Check embedded fields before shortening any public IDs,
            # since JSON escaping can conceal a canary in the surrounding text.
            last = 0
            decoder = json.JSONDecoder()
            for opening in re.finditer(r'\[\s*[\[{"]|\{\s*"', value):
                if opening.start() < last:
                    continue
                try:
                    embedded, last = decoder.raw_decode(value, opening.start())
                except RecursionError:
                    return WITHHELD
                except ValueError:
                    continue
                try:
                    data_policy.inspect_value(embedded, self.category, match)
                except data_policy.PolicyViolation:
                    return WITHHELD
            screened = _DIAGNOSTIC_ID.sub(
                lambda m: "0" if m[0].casefold() in self.public_ids else m[0], value)
            try:
                data_policy.inspect_value(screened, self.category, match, field=field)
            except data_policy.PolicyViolation:
                return WITHHELD
        return value

    def note(self, text):
        if self.category == "patient_aggregate" and validation._numbers(text) - self.released:
            return WITHHELD
        return self.scalar(text)

    def diagnostic(self, message):
        if self.category == "patient_aggregate" and not self.public_fixture and isinstance(message, str):
            def public_quantity(match):
                if match[0].casefold() in self.public_ids:
                    return match[0]
                numbers = validation._numbers(match[0])
                return match[0] if numbers and numbers <= self.public_numbers else WITHHELD

            message = re.sub(r"(?<=number )[^ ]+(?= not found)|(?<=count )[^.]+?(?= needs a matching)",
                             public_quantity, message)
            # Address labels are code-generated. Any other unsupported quantity
            # makes this diagnostic unsafe, including errors without a rejected draft.
            quantities = re.sub(r"\b(?:attempt|finding|claim|issue|assessment|observation|judgements?|receipts?|r) ?_?\d+\b",
                                "", message, flags=re.I)
            quantities = _DIAGNOSTIC_ID.sub(lambda m: " " if m[0].casefold() in self.public_ids else m[0], quantities)
            if validation._numbers(quantities) - self.released:
                return WITHHELD
        return self.scalar(message, diagnostic=True)

    def draft(self, value, schema, field=""):
        alternatives = schema.get("anyOf", schema.get("oneOf"))
        if alternatives:
            schema = min(alternatives, key=lambda item: len(validation.schema_problems(value, item)))
        if isinstance(value, dict):
            # Only specification-defined report fields may be written. Tool payloads,
            # analysis files and unrecognised fields have no fallback representation.
            if schema.get("type") != "object":
                return WITHHELD
            return {key: self.draft(value[key], rule, key) for key, rule in schema.get("properties", {}).items()
                    if key in value}
        if isinstance(value, list):
            if "items" not in schema or len(value) > schema.get("maxItems", 1000):
                return WITHHELD
            return [self.draft(item, schema["items"], field) for item in value]
        if field in {"receipt", "receipts"} and not (isinstance(value, str) and re.fullmatch(r"r_?\d{1,5}", value)):
            return WITHHELD
        if field in {"pmids", "pmid"} and not (isinstance(value, str) and re.fullmatch(r"[1-9]\d{0,8}", value)):
            return WITHHELD
        if field == "proposals" and not (isinstance(value, str) and runtime.RUN_ID.fullmatch(value)):
            return WITHHELD
        if self.category == "patient_aggregate" and field not in {"receipts", "proposals"}:
            if validation._numbers(value, field) - self.released:
                return WITHHELD
        return self.scalar(value, field)


def _claim_coverage(receipts, screen):
    """Compare public fixture expectations by index. Expose labels and lookup IDs only."""
    gold = json.loads(CLAIM_GOLD.read_text())["claims"]
    pages, rulings, papers = {}, {}, {}
    for receipt in receipts:
        value = receipt["value"]
        if receipt["tool"] == claims.PAGE:
            for row in value["claims"]:
                pages[row["text"]] = row
        elif receipt["tool"] == claims.ASSESS:
            rulings.update((row["anchor"], row) for row in value["decisions"])
        elif receipt["tool"] == claims.PAPER:
            papers[receipt["id"]] = value["pmid"]
    rows = []
    for index, expected in enumerate(gold, 1):
        claim = pages.get(expected["text"], {})
        decision = rulings.get(claim.get("anchor"), {})
        label = decision.get("label", claim.get("label"))
        pmids = [p for p in claim.get("pmids", []) if re.fullmatch(r"[1-9]\d{0,8}", p)
                 and screen.scalar(p, "pmid") == p]
        opened = sorted({p for p in papers.values() if p in pmids})
        used = sorted({papers[ref] for proof in decision.get("evidence", [])
                       if (ref := proof.get("receipt")) in papers and papers[ref] in pmids})
        rows.append({"item": index, "expected": expected["expected"], "observed": label if label in claims.LABELS else None,
                     "cited_pmids": pmids, "opened_pmids": opened, "evidence_pmids": used})
    return rows


# Fixed legacy runtime errors can be identified without trusting arbitrary old
# exception text. Newly produced errors carry a discriminator from the runtime.
_STATIC_TOOL_ERRORS = {
    "The requested tool is unavailable for this agent.", "Invalid tool arguments.",
    "Invalid or protected tool arguments.", "The tool could not provide verified evidence.",
}
_LEGACY_OBSERVATION = re.compile(
    r"(?:observation \d{1,2} \([a-z_]{1,32}\): (?:this value needs its exact quote and Methods location|"
    r"use one observation per field|copy the exact Methods location from the source receipt|"
    r"copy a verbatim quote at that Methods location|choose a literal reported value inside that quote)\.\s*)+")


def _step_error(raw, screen):
    detail = raw.get("tool_error", {})
    message = raw.get("result_summary", "")
    if detail.get("kind") == "policy":
        rule, category = detail.get("rule"), detail.get("data_class")
        return {"rule": screen.scalar(rule) if isinstance(rule, str) and re.fullmatch(r"[a-z_]{1,40}", rule) else "withheld",
                "data_class": category if category in data_policy.CLASSES else "untagged"}
    if not isinstance(message, str):
        return None
    if detail.get("kind") != "validation" and message not in _STATIC_TOOL_ERRORS and not (
            raw.get("tool") == "compare_novelty_methods" and _LEGACY_OBSERVATION.fullmatch(message)):
        return None
    return screen.diagnostic(message)


def _snapshot(run, spec, screen):
    receipt_map = {r["id"]: r for r in run.get("receipts", [])}
    for receipt in receipt_map.values():
        if receipt.get("data_class") == "public":
            value = receipt["value"]
            screen.public_ids.update(ref for kind, ref in validation._references(value) if kind in {"pmid", "pmcid"})
            for field, line in validation._scalar_fields(value):
                if field in {"source", "reference"} and re.fullmatch(r"PPR[1-9]\d{0,8}", line, re.I):
                    screen.public_ids.add(line.casefold())
                screen.public_ids.update(m[0].casefold() for m in data_policy._PUBLIC_TRIAL_REGISTRATION.finditer(line))
        elif receipt.get("data_class") != "user_text":
            screen.public_fixture = False
        if screen.category == "patient_aggregate" and data_policy.may_send_to_ai(receipt.get("data_class")):
            numbers = validation._numbers(receipt["value"])
            screen.released.update(numbers)
            if receipt["data_class"] == "public":
                screen.public_numbers.update(numbers)
    steps = []
    for index, raw in enumerate(run.get("steps", []), 1):
        tool = raw.get("tool")
        step = {"step": index, "tool": tool if tool in tools.REGISTRY else None,
                "status": raw.get("status") if raw.get("status") in STATUS else None,
                "model_tier": raw.get("model_tier") if raw.get("model_tier") in ("fast", "strong") else None,
                **{k: _number(raw.get(k)) for k in ("input_tokens", "output_tokens", "cost_usd")}}
        model = raw.get("model")
        http_status = raw.get("provider_http_status")
        if tool is None and step["status"] == "error" and type(http_status) is int and 400 <= http_status <= 599:
            step["provider_http_status"] = http_status
        if isinstance(model, str) and ai_gateway._MODEL.fullmatch(model):
            step["model"] = screen.scalar(model)
        ref = raw.get("receipt_id")
        if isinstance(ref, str) and RECEIPT.fullmatch(ref):
            step["receipt"] = ref
            # Record the actual public lookup, including a full text to abstract fallback.
            record = receipt_map.get(ref, {})
            if tool == "search_variant" and record.get("tool") == tool and record.get("data_class") == "public":
                source = record["value"]
                for field in ("pubmed_query", "europe_pmc_query"):
                    if isinstance(source.get(field), str):
                        step[field] = screen.scalar(source[field], field, public_query=True)
                step["filters"] = [screen.scalar(f, public_query=True) for f in source.get("filters", [])
                                   if isinstance(f, str)]
            if record.get("tool") == claims.PAPER:
                source = record["value"]
                if re.fullmatch(r"[1-9]\d{0,8}", source.get("pmid", "")) and source.get("part") in ("abstract", "full_text"):
                    step["opened"] = {"pmid": screen.scalar(source["pmid"], "pmid"), "part": source["part"]}
        # Summaries can contain a truncated serialized tool result. A step note is
        # a distinct user-visible field, already screened and checked again here.
        step["step_note"] = screen.note(raw.get("step_note", ""))
        if step["status"] == "error":
            diagnostic = _step_error(raw, screen)
            if isinstance(diagnostic, dict):
                step.pop("step_note", None)
                step["policy_refusal"] = diagnostic
            elif diagnostic is not None:
                step["validation_error"] = diagnostic
            exception = (raw.get("tool_error") or {}).get("exception")
            if isinstance(exception, str) and re.fullmatch(r"[A-Z][A-Za-z]{0,40}", exception):
                step["exception"] = exception
        steps.append(step)
    draft = run.get("final_draft")
    if draft is None and run.get("status") == "done":
        draft = run.get("output")
    snapshot = {"id": run["id"], "parent": run.get("parent_run"), "agent": spec.name, "status": run["status"], "reason": screen.diagnostic(run.get("reason", "")),
                "cost_usd": _number(run.get("cost_usd")), "tree_cost_usd": _number(run.get("tree_cost_usd")),
                "validation_errors": [screen.diagnostic(problem) for problem in run.get("validation_errors", [])],
                "final_draft": screen.draft(draft, spec.output_schema) if draft is not None else None, "steps": steps}
    if spec.name == "claim_checker":
        snapshot["claim_checks"] = _claim_coverage(receipt_map.values(), screen)
    return snapshot


class Capture:
    """Live-run scoped hook; no application persistence, network calls or raw transcripts."""
    def __init__(self, directory):
        self.directory = Path(directory)
        self.snapshots = {}
        self.root_ids = []
        self._families = {}
        self._lock = RLock()

    def _remember(self, run, spec, scope, category):
        screen = _Screen(scope, category)
        snapshot = _snapshot(run, spec, screen)
        children = tuple(dict.fromkeys(ref for ref in run.get("children", [])[:spec.max_tool_calls]
                                       if isinstance(ref, str) and runtime.RUN_ID.fullmatch(ref)))
        with self._lock:
            previous = self.snapshots.get(run["id"])
            # A read of a running child can race its completion in a worker.
            if not previous or previous[0]["status"] == runtime.ACTIVE or run["status"] != runtime.ACTIVE:
                self.snapshots[run["id"]] = snapshot, children, screen
        return children

    def _family(self, run, spec, registry, store, project, user):
        with ai_gateway.scope(store.root, project_id=project, user=user) as scope:
            data = lifecycle.load(store, project)
            category = "patient_aggregate" if data.get("study_type") == study_types.CLINICAL else "user_text"
            refs = self._remember(run, spec, scope, category)
            pending = [(run["id"], ref) for ref in refs]
            seen = {run["id"]}
            # The runtime's root tool-call ceiling also bounds the number of possible
            # delegated runs. Follow only the declared links in this project.
            while pending and len(seen) <= spec.max_tool_calls:
                parent_id, child_id = pending.pop(0)
                if child_id in seen:
                    continue
                seen.add(child_id)
                try:
                    child = runtime.load_run(store, project, child_id)
                except (FileNotFoundError, ValueError, KeyError):
                    continue
                child_spec = registry.get(child.get("name"))
                if not child_spec or child.get("id") != child_id or child.get("parent_run") != parent_id:
                    continue
                children = self._remember(child, child_spec, scope, category)
                pending.extend((child_id, ref) for ref in children)

    def __enter__(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        original = runtime.run_agent

        def collect(spec, *args, **kwargs):
            run = original(spec, *args, **kwargs)
            store, project = kwargs.get("store"), kwargs["project"]
            current = ai_gateway.current_scope()
            if store is None and current is not None:
                store = storage.Store(current.workspace)
            family = (spec, kwargs.get("subagents") or {}, store, project, kwargs.get("user"))
            try:
                self._family(run, *family)
            except FileNotFoundError:
                # A late sibling can finish after the test workspace has closed.
                # Any genuine partial trace captured by its parent stays available.
                pass
            if not run.get("parent_run"):
                with self._lock:
                    self.root_ids.append(run["id"])
                    if run.get("children"):
                        self._families[run["id"]] = family
            return run

        self._hook = patch.object(runtime, "run_agent", collect)
        self._hook.start()
        return self

    def __exit__(self, *_):
        self._hook.stop()

    def _write(self, suite, case_id, passed, metrics, reason, run_id):
        if not all(isinstance(s, str) and SLUG.fullmatch(s) for s in (suite, case_id)):
            raise ValueError("Choose a repository benchmark suite and case ID.")
        family = self._families.get(run_id)
        if family:
            spec, registry, store, project, user = family
            try:
                current = runtime.load_run(store, project, run_id)
                if current.get("id") == run_id and not current.get("parent_run") and current.get("name") == spec.name:
                    self._family(current, spec, registry, store, project, user)
            except FileNotFoundError:
                pass
        with self._lock:
            snapshots = self.snapshots.copy()
        snapshot, children, screen = snapshots.get(run_id, (None, (), None))
        measures = {}
        for key, value in metrics.items():
            if key not in METRICS:
                continue
            def measure(item):
                if type(item) is bool or item is None:
                    return item
                if type(item) in (float, int):
                    return _number(item)
                return screen.scalar(item, key) if screen and isinstance(item, str) else WITHHELD
            measures[key] = [measure(item) for item in value] if isinstance(value, list) else measure(value)
        children_out, missing = [], []
        pending = [(run_id, child_id) for child_id in children]
        seen = {run_id}
        while pending:
            parent_id, child_id = pending.pop(0)
            if child_id in seen:
                continue
            seen.add(child_id)
            child_record = snapshots.get(child_id)
            if child_record and child_record[0]["parent"] == parent_id:
                child, descendants, _ = child_record
                children_out.append(child)
                pending.extend((child_id, ref) for ref in descendants)
            else:
                missing.append(child_id)
        item = {"suite": suite, "case": case_id, "passed": bool(passed), "metrics": measures, "omission": reason,
                "run": snapshot, "children": children_out, "missing_children": missing}
        path = self.directory / f"{suite}-{case_id}.json"
        storage.write_json(path, item)
        return path

    def write_case(self, suite, entry):
        run_id = entry.get("run", {}).get("id")
        return self._write(suite, entry["case"], entry["passed"], entry.get("metrics", {}),
                           None if run_id in self.snapshots else "no_run_snapshot", run_id)

    def write_missing(self, suite, case_id, reason="not_run", run_id=None):
        if reason not in REASONS:
            raise ValueError("Use an omission category without exception text.")
        return self._write(suite, case_id, False, {}, reason, run_id)
