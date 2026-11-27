"""HTTP access records have a fixed vocabulary. URL parameters are never logged."""
from datetime import datetime, timezone
import json
import re
import sys
from time import monotonic
from urllib.parse import unquote


# Render constant templates, including for failed requests. A new endpoint
# safely appears as "unmatched" until its template is added here.
_PROJECT = "/api/research-projects/{id}"
_TEMPLATES = (
    "/healthz /privacy /terms /api/data-policy /api/privacy /api/privacy/export /api/privacy/lab-consent "
    "/api/privacy/delete-project /api/privacy/delete-all /api/feedback /api/owner/ai-usage "
    "/api/scientist /api/memory /api/jobs/{id} /api/datasets /api/datasets/{id}/{file} /api/workflows "
    "/api/projects /api/projects/{id} /api/research-projects /api/research-projects/study-types /api/research-projects/demo"
).split()
_TEMPLATES += ["/api/projects/{id}/" + action for action in
               "delong resume memory publication zenodo artifacts/{path}".split()]
_TEMPLATES += ["/api/research/" + action for action in (
    "upload/{file} suggest source-fit sources sources/{id} fetch multisite planner mapping plan review-plans "
    "review-plans/{id} review-plans/{id}/pubmed review-plans/{id}/manual-screen/{pmid} "
    "review-plans/{id}/screen review-plans/{id}/trials review-plans/{id}/trial-results/{id}").split()]
_TEMPLATES += [_PROJECT] + [_PROJECT + "/" + action for action in (
    "agents agents/start agents/{id}/stop agents/{id}/retry agents/{id}/screen-search agents/proposals/{id}/apply agents/proposals/{id}/dismiss "
    "ai-log evo evo/approve evo/{stage} run-kit run-kit/start run-kit/stop run-kit/retry run-kit/approve "
    "run-kit/download/{id}/{file} stage/{stage} ask/draft ask/query ask/confirm ask/rerun pieces screening/{pmid} "
    "know know/start know/stop know/trial-results/{id} resources feasibility design design/job design/propose design/save design/lock design/lock-review "
    "design/power simulate simulate/dose-response simulate/measurement simulate/run simulate/what-if simulate/cohort/{id} "
    "gap gap/full-text gap/phrase gap/plan evidence evidence/full-text evidence/{pmid} findings "
    "analyse analyse/template/{file} analyse/result/{id} analyse/figure/{id}/{plot}/{format} analyse/inspect "
    "analyse/confirm analyse/run analyse/calibrate/{id} analyse/orthology/refresh "
    "clinical clinical/rates clinical/rates/match clinical/template/{file} clinical/result/{id} clinical/results "
    "clinical/result/{id}/statistics clinical/figure/{id}/{plot}/{format} "
    "write write/disclosure write/export/{format} write/figures/{id} write/generate write/save write/accept write/polish "
    "write/package write/zenodo").split()]


def _pattern(template):
    parts = template.split("/")
    return re.compile("/".join(".+" if p == "{path}" else "[^/]+" if p.startswith("{") else re.escape(p) for p in parts))


_ROUTES = [(template, _pattern(template)) for template in _TEMPLATES]


def route_template(target, static, runtime_prefix):
    if not target.startswith("/"):
        return "unmatched"
    path = unquote(target.partition("?")[0]).rstrip("/") or "/"
    if path in static:
        return path
    if path.startswith("/" + runtime_prefix + "/"):
        return "/" + runtime_prefix + "/{asset}"
    return next((template for template, pattern in _ROUTES if pattern.fullmatch(path)), "unmatched")


def write_record(method, route, status, started, workspace_hash):
    record = {"event": "http_request", "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
              "method": method if method in ("GET", "POST", "HEAD", "PUT", "PATCH", "DELETE", "OPTIONS") else "OTHER",
              "route": route, "status": int(status), "duration_ms": round((monotonic() - started) * 1000, 2),
              "workspace_hash": workspace_hash}
    sys.stderr.write(json.dumps(record, separators=(",", ":")) + "\n")


def write_connection_error():
    record = {"event": "http_connection_error", "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds")}
    sys.stderr.write(json.dumps(record, separators=(",", ":")) + "\n")
