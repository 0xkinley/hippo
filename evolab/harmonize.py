"""Confirm a common schema before developing on one source and testing on others."""
import json
import re

import numpy as np

from . import ai_planner


def normalized(name):
    return re.sub(r"[\s_]+", "", name).casefold()


def _suggest_ai(primary, available, send=None):
    if not primary or not available:
        return {}
    target = ai_planner.connection()
    schema = {"type": "object", "properties": {"pairs": {"type": "array", "items": {
        "type": "object", "properties": {"primary": {"enum": primary}, "source": {"enum": available}},
        "required": ["primary", "source"]}}}, "required": ["pairs"]}
    prompt = ("Match columns only when their names indicate the same measurement. Omit uncertain pairs. "
              + json.dumps({"primary": primary, "source": available}))
    try:
        response = (send or ai_planner._request)("POST", target["url"] + "/api/chat", {
            "model": target["model"], "stream": False, "think": False, "format": schema,
            "options": {"temperature": 0}, "messages": [{"role": "user", "content": prompt}]}, 35)
        pairs = json.loads(response["message"]["content"])["pairs"]
        matched = {}
        for pair in pairs:
            a, b = pair["primary"], pair["source"]
            if a in primary and b in available and a not in matched and b not in matched.values():
                matched[a] = b
        return matched
    except (OSError, TypeError, ValueError, KeyError):
        return {}


def _schema(store, dataset):
    from . import tabular
    header, body, meta = tabular.load_table(store, dataset)
    if len(set(header)) != len(header):
        raise ValueError(f"Duplicate column names in {meta['filename']}. Give each column a unique header.")
    columns = {}
    for n, col in enumerate(tabular.describe(header, body)):
        values = [tabular.clean_label(row[n]) for row in body]
        values = [v for v in values if v.lower() not in tabular.MISSING]
        levels = sorted(set(values))
        field = {"kind": col["kind"], "labels": levels if len(levels) <= tabular.MAX_CLASSES else []}
        if col["kind"] == "numeric":
            numbers = [v for s in values if isinstance(v := tabular.as_number(s), float) and np.isfinite(v)]
            if numbers:
                field["range"] = np.quantile(numbers, [0.05, 0.95]).tolist()
        columns[col["name"]] = field
    return {"dataset": dataset, "name": (meta.get("source") or {}).get("name") or meta["filename"],
            "filename": meta["filename"], "sha256": meta["sha256"], "source": meta.get("source"),
            "rows": len(body), "fields": columns}


def _heart(schema):
    from .datasources import HEART_SITES
    return HEART_SITES.get((schema["source"] or {}).get("id"))


def _catalog_outcome(schema, column):
    from .datasources import BY_ID
    identifier = (schema["source"] or {}).get("id")
    entry = BY_ID.get(identifier)
    if not entry or column != entry["outcome"]:
        return None
    outcomes = {1480: "liver disease diagnosis", 55: "survival with hepatitis", 42972: "chronic kidney disease diagnosis"}
    return outcomes.get(identifier) or ("angiographic heart disease" if _heart(schema) else None)


def matches(primary, other, target, use_ai, send=None):
    # Numbered headers carry no measurement identity across different datasets.
    # The heart releases below have a documented crosswalk for a subset of these fields.
    def meaningful(name):
        return not re.fullmatch(r"(?:v|x|var|column|feature)[_ ]?\d+", name, re.I)
    fields = [name for name in primary["fields"] if meaningful(name)]
    available = [name for name in other["fields"] if meaningful(name)]
    mapping = {name: name for name in fields if name in available}
    for name in fields:
        if name not in mapping:
            choices = [b for b in available if normalized(b) == normalized(name) and b not in mapping.values()]
            if len(choices) == 1:
                mapping[name] = choices[0]
    if _heart(primary) and _heart(other):
        # These OpenML releases include ordinal recodings. Only offer documented, comparable predictors.
        def aliases(schema):
            site = _heart(schema)
            return {"age": "V1", "sex": "V2", "cp": "V3", "outcome": "Class"} if site["coded"] else {
                "age": "age", "sex": "sex", "cp": "cp", "outcome": "num"}
        if _heart(primary)["coded"] or _heart(other)["coded"]:
            mapping = {a: aliases(other)[key] for key, a in aliases(primary).items()}
    elif use_ai:
        mapping.update(_suggest_ai([a for a in fields if a not in mapping],
                                   [b for b in available if b not in mapping.values()], send))
    return mapping


def default_labels(schema, name, binary_heart):
    levels = schema["fields"].get(name, {}).get("labels", [])
    site = _heart(schema)
    if binary_heart and site and name == site["outcome"]:
        zero = "1" if site["coded"] else "0"
        return {v: "no" if v == zero else "yes" for v in levels}
    return {v: v for v in levels}


def inspect(store, payload, confirm=False, send=None):
    ids, target = payload.get("datasets"), payload.get("target")
    if not isinstance(ids, list) or len(ids) < 2 or not all(isinstance(v, str) for v in ids) or len(ids) != len(set(ids)):
        raise ValueError("Choose at least two different datasets, with the development source first.")
    schemas = [_schema(store, dataset) for dataset in ids]
    primary = schemas[0]
    if target not in primary["fields"] or len(primary["fields"][target]["labels"]) < 2:
        raise ValueError("Choose an outcome with 2 to 20 classes in the development source.")
    edits = payload.get("mapping")
    if confirm and (payload.get("confirmed") is not True or not isinstance(edits, list)
                    or [s.get("dataset") for s in edits] != ids):
        raise ValueError("Review and confirm the column and outcome mappings for this basket.")
    binary_heart = bool(_heart(primary) and target == _heart(primary)["outcome"])
    mappings = []
    for i, schema in enumerate(schemas):
        if confirm:
            columns, labels = edits[i].get("columns"), edits[i].get("labels")
        else:
            columns = ({v: v for v in primary["fields"]} if i == 0 else
                       matches(primary, schema, target, payload.get("use_ai") is True, send))
            labels = default_labels(schema, columns.get(target), binary_heart)
        if not isinstance(columns, dict) or not isinstance(labels, dict):
            raise ValueError("Every source needs a column and an outcome mapping.")
        columns = {k: v for k, v in columns.items() if v}
        dev_outcome, site_outcome = _catalog_outcome(primary, target), _catalog_outcome(schema, columns.get(target))
        if dev_outcome and site_outcome and dev_outcome != site_outcome:
            if confirm:
                raise ValueError(f"{primary['name']} records {dev_outcome} and {schema['name']} records {site_outcome}. "
                                 "Choose a shared outcome or remove this source.")
            del columns[target]
            labels = {}
        if (any(k not in primary["fields"] or v not in schema["fields"] for k, v in columns.items())
                or len(set(columns.values())) != len(columns)
                or (i == 0 and columns != {v: v for v in primary["fields"]})):
            raise ValueError("Choose distinct, existing columns. Keep the development headers fixed.")
        if confirm:
            raw = schema["fields"].get(columns.get(target), {}).get("labels", [])
            if (not raw or set(labels) != set(raw) or any(not isinstance(v, str) or not v.strip() or
                    v.strip().lower() in {"na","nan","null","none","n/a","-","?","missing"} for v in labels.values())):
                raise ValueError(f"Map every observed outcome label in {schema['name']}.")
            labels = {k: v.strip() for k, v in labels.items()}
            if len(set(labels.values())) < 2 or (i and set(labels.values()) != set(mappings[0]["labels"].values())):
                raise ValueError(f"Outcome classes do not align in {schema['name']}. Review the label mapping.")
        mappings.append({"dataset": schema["dataset"], "columns": columns, "labels": labels})
    common = [v for v in primary["fields"] if v != target and all(v in s["columns"] for s in mappings)]
    if confirm and not common:
        raise ValueError("Map at least one predictor shared by every source.")
    for schema, mapping in zip(schemas, mappings):
        used = {mapping["columns"][k] for k in [*common, target] if k in mapping["columns"]}
        mapping["unused"] = [b for b in schema["fields"] if b not in used]
        warnings = []
        for a in common:
            b = mapping["columns"][a]
            x, y = primary["fields"][a], schema["fields"][b]
            if x["kind"] == "numeric" and y["kind"] == "category":
                warnings.append(f"{a} maps to nonnumeric {b}. Check the coding or omit this column.")
                if confirm and a not in payload.get("exclude", []):
                    raise ValueError(warnings[-1])
            if "range" in x and "range" in y:
                lo, hi = x["range"]
                low, high = y["range"]
                spans = sorted([hi-lo, high-low])
                if high < lo or low > hi or (spans[0] > 0 and spans[1] > 5*spans[0]):
                    warnings.append(f"{a} / {b}: middle 90% is {lo:g}–{hi:g} vs {low:g}–{high:g}. Check units. Values stay as supplied.")
        mapping["warnings"] = warnings
    sources = [{k: v for k, v in schema.items() if k != "fields"} for schema in schemas]
    result = {"mode": "external-validation", "development": ids[0], "sources": sources, "target": target,
              "mapping": mappings, "common": common}
    if not confirm:
        result["fields"] = [schema["fields"] for schema in schemas]
    return result


def aligned(header, body, basket, index):
    from . import tabular
    mapping = basket["mapping"][index]
    target = basket["target"]
    names = [*basket["common"], target]
    positions = [header.index(mapping["columns"][key]) for key in names]
    rows = []
    for row in body:
        values = [row[p] for p in positions]
        label = tabular.clean_label(values[-1])
        if label.lower() in tabular.MISSING:
            continue
        values[-1] = mapping["labels"][label]
        rows.append(values)
    return names, rows


def external_matrix(header, body, target, classes, names, sources, descriptions):
    """Apply the development feature layout, including its category levels and their order."""
    from . import tabular
    matrix = np.empty((len(body), len(names)))
    for j, (encoded, field) in enumerate(zip(names, sources)):
        index = header.index(field)
        for i, row in enumerate(body):
            value = row[index].strip()
            if descriptions[field]["kind"] == "numeric":
                number = tabular.as_number(value)
                matrix[i, j] = number if isinstance(number, float) and np.isfinite(number) else np.nan
            else:
                matrix[i, j] = np.nan if value.lower() in tabular.MISSING else float(encoded == f"{field} = {value}")
    labels = np.array([classes.index(row[header.index(target)]) for row in body])
    return matrix, labels


def report_section(state):
    basket = state.get("plan", {}).get("basket")
    if not basket:
        return []
    lines = ["", "## External validation", "",
             "The selected configuration and baseline were fitted on development training rows. Each external source was opened after selection.",
             "", "| Source | Labelled rows | Selected | Baseline | Gain | Paired 95% interval | Exact replay |",
             "|---|---:|---:|---:|---:|---|---|"]
    for row in state["verification"].get("external", []):
        ci = " to ".join(f"{v:+.4f}" for v in row["interval"]) if row["interval"] else "unavailable"
        lines.append(f"| {row['source']} | {row['rows']} | {row['candidate']:.4f} | {row['baseline']:.4f} | "
                     f"{row['gain']:+.4f} | {ci} | {'matched' if row['replayed'] else 'failed'} |")
    lines += ["", "### Data sources", ""]
    for i, s in enumerate(basket["sources"]):
        meta = s.get("source") or {}
        role = "development" if i == 0 else "external exam"
        source = (f"{meta['url']}, licence {meta['licence']}. {meta.get('citation') or 'Cite the dataset record.'}"
                  if meta else "Local author upload. Citation and licence were not supplied.")
        lines.append(f"- {s['name']} ({role}), SHA-256 `{s['sha256']}`. {source}")
    return lines + [""]
