"""Reserve a whole live evaluation's budget across temporary workspaces and worker threads."""
from collections import Counter, defaultdict
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from decimal import Decimal
import json
import os
from pathlib import Path
from threading import Condition
from unittest.mock import patch

from evolab import ai_gateway, hosting

# Standard OpenAI tariffs used in the benchmark (nano-USD per token, identical for each dated snapshot).
TARIFF = {"gpt-4.1-mini": (400, 100, 1600), "gpt-4.1": (2000, 500, 8000)}
SUITES = frozenset("summary search novelty extraction feasibility design ethics qa audit interpretation claims panel journals appraisal".split())
NANO = 1_000_000_000


def _model(name):
    if isinstance(name, str):
        family = name.removesuffix("-2025-04-14")
        if family in TARIFF:
            return family
    return None


class LiveMeter:
    """One CLI invocation. Every reserved or uncertain charge counts towards the cap."""
    def __init__(self, budget, directory=None):
        value = Decimal(str(budget))
        if not value.is_finite() or not 0 < value <= 3:
            raise ValueError("Choose a live evaluation budget above zero and at most USD 3.")
        self.limit = int(value * NANO)
        self.directory = Path(directory) if directory is not None else None
        self._suite = ContextVar("live_evaluation_suite", default="unassigned")
        self._condition = Condition()
        self._upper = self._peak = self._workers = 0
        self._closed = False
        self._entered = False
        self._records = []
        self._stack = ExitStack()
        self._journal = None

    def __enter__(self):
        if self._entered:
            raise ValueError("Start a new meter for a new evaluation.")
        self._entered = True
        try:
            if self.directory is not None:
                self._journal = self._stack.enter_context(open(self.directory / "usage.jsonl",
                    "x", encoding="utf-8", opener=lambda path,flags:os.open(path,flags,0o600)))
            self._original = ai_gateway._transport
            self._start = hosting.start_worker
            self._stack.enter_context(patch.object(ai_gateway, "_transport", self._transport))
            self._stack.enter_context(patch.object(hosting, "start_worker", self._start_worker))
            with self._condition:
                self._event("start", {"budget_nano_usd": self.limit})
            return self
        except BaseException:
            self._stack.close()
            raise

    def __exit__(self, *exc):
        try:
            with self._condition:
                self._closed = True
                # A timed-out run can still have an HTTP response in flight. Keep the
                # meter installed until every worker exits, including nested workers.
                self._condition.wait_for(lambda: self._workers == 0 and
                                         all(r["status"] != "reserved" for r in self._records))
                self._event("end", {"upper_bound_nano_usd": self._upper})
        finally:
            self._stack.close()

    def _start_worker(self, store, target, *args, **kwargs):
        with self._condition:
            if self._closed:
                raise ai_gateway.GatewayRefused("agent_budget")
            self._workers += 1

        def finished():
            with self._condition:
                self._workers -= 1
                self._condition.notify_all()

        def work():
            try:
                return target(*args)
            finally:
                finished()
        try:
            return self._start(store, work, **kwargs)
        except BaseException:
            finished()
            raise

    @contextmanager
    def suite(self, name):
        if name not in SUITES:
            raise ValueError("Choose a registered benchmark suite.")
        token = self._suite.set(name)
        try:
            yield self
        finally:
            self._suite.reset(token)

    def _event(self, event, fields):
        if self._journal:
            self._journal.write(json.dumps({"event":event, **fields}, allow_nan=False) + "\n")
            self._journal.flush()
            os.fsync(self._journal.fileno())

    @property
    def remaining_usd(self):
        with self._condition:
            return (self.limit - self._upper) / NANO

    def _transport(self, provider, url, raw, timeout, key):
        payload = json.loads(raw)
        model = _model(payload.get("model"))
        outputs = payload.get("max_output_tokens")
        if (provider != "openai" or not model or payload.get("service_tier") != "default"
                or type(outputs) is not int or not 16 <= outputs <= 32768
                or any(tool.get("type") != "function" for tool in payload.get("tools", ()))):
            raise ai_gateway.GatewayRefused("pricing", "The evaluation needs the benchmark's standard model and tariff.")
        inputs = len(raw) + 256
        normal, cached_rate, output_rate = TARIFF[model]
        reservation = normal * inputs + output_rate * outputs
        with self._condition:
            if self._closed or self._upper + reservation > self.limit:
                raise ai_gateway.GatewayRefused("agent_budget")
            row = {"request": len(self._records)+1, "suite":self._suite.get(), "model":model,
                   "reserved_nano_usd":reservation, "upper_bound_nano_usd":reservation, "status":"reserved"}
            # Disk/accounting failure here prevents dispatch. Never persist the body or credential.
            self._event("reserve", row)
            self._upper += reservation
            self._peak = max(self._peak, self._upper)
            self._records.append(row)
        settlement = {"status":"unknown","upper_bound_nano_usd":reservation}
        try:
            response = self._original(provider, url, raw, timeout, key)
            if (not isinstance(response, dict) or _model(response.get("model")) != model
                    or response.get("service_tier", "default") != "default"):
                return response
            usage = response.get("usage")
            if not isinstance(usage, dict):
                return response
            actual_in, actual_out = usage.get("input_tokens"), usage.get("output_tokens")
            if not (type(actual_in) is int and 0 <= actual_in <= inputs and type(actual_out) is int and 0 <= actual_out <= outputs):
                return response
            detail = usage.get("input_tokens_details")
            cached = detail.get("cached_tokens") if isinstance(detail, dict) else None
            settlement.update(input_tokens=actual_in, output_tokens=actual_out)
            if type(cached) is int and 0 <= cached <= actual_in:
                cost = normal * (actual_in-cached) + cached_rate * cached + output_rate * actual_out
                settlement.update(status="provider", cached_tokens=cached, cost_nano_usd=cost, upper_bound_nano_usd=cost)
            else:
                settlement.update(status="unknown_cache", upper_bound_nano_usd=normal*actual_in+output_rate*actual_out)
            return response
        finally:
            with self._condition:
                row.update(settlement)
                self._upper += row["upper_bound_nano_usd"] - reservation
                try:
                    self._event("settle", row)
                finally:
                    self._condition.notify_all()

    def summary(self):
        with self._condition:
            by_suite, by_model = defaultdict(Counter), defaultdict(Counter)
            totals = Counter(requests=0,provider_reports=0,pending=0,unknown=0,input_tokens=0,
                             output_tokens=0,cached_tokens=0,provider_cost_nano_usd=0,unknown_max_nano_usd=0)
            for row in self._records:
                known = row["status"] == "provider"
                counts = Counter(requests=1, provider_reports=int(known), pending=int(row["status"] == "reserved"),
                                 unknown=int(not known), input_tokens=row.get("input_tokens",0),
                                 output_tokens=row.get("output_tokens",0), cached_tokens=row.get("cached_tokens",0),
                                 provider_cost_nano_usd=row.get("cost_nano_usd",0),
                                 unknown_max_nano_usd=0 if known else row["upper_bound_nano_usd"])
                totals.update(counts)
                by_suite[row["suite"]].update(counts)
                by_model[row["model"]].update(counts)
            return {**totals, "budget_usd":self.limit/NANO, "peak_reserved_or_spent_usd":self._peak/NANO,
                    "upper_bound_usd":self._upper/NANO, "provider_cost_usd":totals["provider_cost_nano_usd"]/NANO,
                    "unknown_max_usd":totals["unknown_max_nano_usd"]/NANO,
                    "suites":{k:dict(v) for k,v in by_suite.items()}, "models":{k:dict(v) for k,v in by_model.items()}}
