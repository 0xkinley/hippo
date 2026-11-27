"""Signed owner-only usage reporting for the pilot's gateway and agent runs."""
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import re
import stat

from . import ai_gateway as gateway
from .storage import read_json


def _workspace(root, identity):
    folder = root if identity == gateway._identity("local") else root / "users" / identity
    return folder if folder.is_dir() and folder.resolve() == folder else None


def _project_folders(workspace, name, pattern):
    return [p for p in (workspace / name).glob("*") if pattern.fullmatch(p.name) and p.is_dir() and p.resolve() == p]


def _retained_receipts(workspace):
    folders = [workspace / ".ai-usage"]
    for name, pattern in (("research", gateway._PROJECT), ("projects", gateway._PROJECT), ("review-plans", gateway._REVIEW)):
        folders.extend(_project_folders(workspace, name, pattern))
    for folder in folders:
        if folder.resolve() != folder or not ((folder / "ai-log.jsonl").is_file() or (folder / ".ai-pending").is_dir()):
            continue
        for record in gateway._read_project_log(folder):
            if record.get("request_id"):
                yield record


def _day(day, account, bill, receipts, today, cap):
    tools = list(bill.get("tools", []))
    for r in receipts:
        if r.get("provider") and r.get("model"):
            tool = {k: r[k] for k in ("provider", "model", "requested_model", "model_version") if r.get(k)}
            if tool not in tools:
                tools.append(tool)
    amount = bill["nano_usd"] / 10**9
    row = {"day": day, "user_hash": account, "calls": bill["calls"], "estimated_cost_usd": amount, "tools": tools,
           "daily_remaining_usd": max(0, cap - amount) if day == today else None}
    for key in ("input_tokens", "output_tokens"):
        if bill.get("token_calls", 0) == bill["calls"]:
            row[key] = bill.get(key, 0)
        elif len(receipts) == bill["calls"] and all(type(r.get(key)) is int and r.get("usage_source") == "provider" for r in receipts):
            row[key] = sum(r[key] for r in receipts)
        else:
            row[key] = None
    return row


def _totals(rows, key, length):
    groups = defaultdict(list)
    for row in rows:
        groups[row["day"][:length]].append(row)
    totals = {}
    for date, members in groups.items():
        total = {key: date, "estimated_cost_usd": round(sum(r["estimated_cost_usd"] for r in members), 9)}
        for field in ("calls", "input_tokens", "output_tokens"):
            values = [r[field] for r in members]
            total[field] = sum(values) if None not in values else None
        totals[date] = total
    return totals


def _runs(workspace, account, known_days):
    for project in _project_folders(workspace, "research", gateway._PROJECT):
        for path in (project / "agents").glob("*.json"):
            if not re.fullmatch(r"[a-f0-9]{16}", path.stem) or path.resolve() != path:
                continue
            try:
                info = path.stat()
                if info.st_nlink != 1 or not stat.S_ISREG(info.st_mode):
                    continue
                run = read_json(path)
            except (FileNotFoundError, ValueError):
                continue
            if not isinstance(run, dict) or run.get("id") != path.stem:
                continue
            source = run.get("usage_source")
            # Historical runs stored reservations and provider counts in the same fields.
            # A completed same-day run is verifiable when every call that day had reported usage.
            start, end = (str(run.get(field) or "")[:10] for field in ("started", "finished"))
            confirmed = source == "provider" or (
                source is None and run.get("status") == "done" and start == end and start in known_days)
            if run.get("status") == "interrupted" or (run.get("status") == "running" and any(
                    step.get("status") == "running" for step in run.get("steps", []) if isinstance(step, dict))):
                confirmed = False
            yield {"run_id": run["id"], "agent": run.get("name"), "project_id": project.name, "user_hash": account,
                   **{k: run.get(k) for k in ("started", "status", "cost_usd")},
                   **{k: run.get(k) if confirmed else None for k in ("input_tokens", "output_tokens")}}


def report(hosting_root, user):
    if not gateway.is_owner(user):
        raise PermissionError("Owner access is required.")
    root = Path(hosting_root).resolve()
    ledger = gateway._ledger(gateway._global_path(root))
    today = datetime.fromtimestamp(gateway.time(), tz=timezone.utc).date().isoformat()
    daily_cap = float(gateway._decimal("EVOLAB_AI_DAILY_USD_PER_USER", 1))
    month_cap = float(gateway._decimal("EVOLAB_AI_MONTHLY_USD_TOTAL", 20))
    accounts = defaultdict(dict)
    for day, users in ledger["days"].items():
        for identity, bill in users.items():
            accounts[identity][day] = bill
    # Runs can finish without dispatch (e.g. a disabled provider).
    accounts.update({p.name: {} for p in _project_folders(root, "users", gateway._REVIEW) if p.name not in accounts})
    days, runs = [], []
    for identity, bills in accounts.items():
        workspace = _workspace(root, identity)
        legacy = {day for day, bill in bills.items() if
                  bill.get("token_calls", 0) < bill["calls"] or bill.get("attributed_calls", 0) < bill["calls"]}
        receipts = defaultdict(dict)
        if workspace and legacy:
            for receipt in _retained_receipts(workspace):
                day = receipt.get("time", "")[:10]
                if day in legacy:
                    receipts[day][receipt["request_id"]] = receipt
        account_days = [_day(day, identity, bill, receipts[day].values(), today, daily_cap)
                        for day, bill in bills.items()]
        days.extend(account_days)
        if workspace:
            known_days = {row["day"] for row in account_days if row["input_tokens"] is not None and row["output_tokens"] is not None}
            runs.extend(_runs(workspace, identity, known_days))
    days.sort(key=lambda row: (row["day"], row["user_hash"]), reverse=True)
    months = _totals(days, "month", 7)
    for month, anonymous_spend in ledger.get("deleted_account_spend", {}).items():
        row = months.setdefault(month, {"month":month, "estimated_cost_usd":0})
        row["estimated_cost_usd"] = round(row["estimated_cost_usd"] + anonymous_spend / 10**9, 9)
        # The deletion policy retains only the amount needed to enforce the global cap.
        row.update(calls=None, input_tokens=None, output_tokens=None)
    month = today[:7]
    return {"days": days, "daily_totals": list(_totals(days, "day", 10).values()),
            "months": [months[k] for k in sorted(months, reverse=True)],
            "runs": sorted(runs, key=lambda r:r["started"] or "", reverse=True),
            "caps": {"day":today, "month":month, "daily_cap_usd":daily_cap, "monthly_cap_usd":month_cap,
                     "monthly_remaining_usd":max(0, month_cap - months.get(month, {}).get("estimated_cost_usd", 0))}}
