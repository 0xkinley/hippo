"""Sandbox for AI-written feature code.

The agent may write exactly one function:

    def make_features(X, columns):
        ...
        return <2-D array with 1 to 5 new columns, one row per input row>

X is a float array of the predictor columns (NaN where missing) and `columns` their names.
The function never receives the outcome.

Layers of protection:
1. Allow-list: the code is parsed and rejected unless it uses only arithmetic, comparisons,
   simple statements, a short list of NumPy functions and array methods, and a few safe
   built-ins. No imports, loops, file, network, attribute tricks or dunder names are possible.
2. Restricted execution: it runs with a minimal set of built-ins and only `np` in scope.
3. Property checks on made-up data before it touches real data: right shape, finite enough,
   deterministic, and row-independent (each row's features depend only on that row, so the
   code can't use other rows, including the sealed final-exam rows).
4. A separate Python process with a CPU-time limit and a wall-clock timeout.
"""

import ast
import hashlib
import json
import sys

import numpy as np

NUMPY_FUNCTIONS = {
    "abs", "absolute", "sqrt", "log", "log1p", "log2", "log10", "exp", "expm1", "clip", "where", "maximum", "minimum",
    "fmax", "fmin", "nan_to_num", "isnan", "isfinite", "column_stack", "stack", "hstack", "square", "power", "sign", "floor",
    "ceil", "round", "divide", "multiply", "add", "subtract", "logical_and", "logical_or", "logical_not", "greater", "less",
    "greater_equal", "less_equal", "equal", "hypot", "tanh", "arctan", "sin", "cos", "zeros_like", "ones_like", "full_like",
    "nanmax", "nanmin", "nansum", "nanmean", "asarray", "float64", "reciprocal", "cbrt", "exp2",
}
NUMPY_CONSTANTS = {"nan", "pi", "e", "inf"}
ARRAY_METHODS = {"reshape", "astype", "clip", "sum", "mean", "max", "min", "copy", "ravel", "T", "index"}
BUILTINS = {"len": len, "min": min, "max": max, "abs": abs, "float": float, "int": int, "bool": bool,
            "True": True, "False": False, "None": None}
ALLOWED_NODES = (
    ast.Module, ast.FunctionDef, ast.arguments, ast.arg, ast.Return, ast.Assign, ast.AugAssign, ast.Name, ast.Load,
    ast.Store, ast.Constant, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Subscript, ast.Slice,
    ast.Tuple, ast.List, ast.Call, ast.Attribute, ast.keyword, ast.If, ast.Expr,
    ast.operator, ast.unaryop, ast.boolop, ast.cmpop, ast.expr_context,
)
BANNED_OPERATORS = (ast.Pow, ast.LShift, ast.RShift, ast.MatMult)
MAX_CODE = 4000
MAX_NEW_COLUMNS = 5


def validate_source(code):
    """Reject anything outside the allow-list. Returns the parsed tree."""
    if not isinstance(code, str) or not code.strip():
        raise ValueError("No code was written.")
    if len(code) > MAX_CODE:
        raise ValueError("The code is longer than 4,000 characters.")
    try:
        tree = ast.parse(code)
    except SyntaxError as error:
        raise ValueError(f"The code doesn't parse: {error.msg} (line {error.lineno}).") from None
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    if len(tree.body) != 1 or len(functions) != 1 or functions[0].name != "make_features":
        raise ValueError("The code must define exactly one function, make_features(X, columns), and nothing else.")
    arguments = functions[0].args
    if [arg.arg for arg in arguments.args] != ["X", "columns"] or arguments.vararg or arguments.kwarg or functions[0].decorator_list:
        raise ValueError("The function must be declared as make_features(X, columns).")
    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED_NODES):
            raise ValueError(f"'{type(node).__name__}' isn't allowed (no imports, loops, comprehensions, lambdas, classes, with or try).")
        if isinstance(node, BANNED_OPERATORS):
            raise ValueError("The operators **, <<, >> and @ aren't allowed; use np.power or np.square instead.")
        if isinstance(node, ast.Name) and (node.id.startswith("_") or node.id in ("eval", "exec", "open", "compile", "globals",
                                                                                  "locals", "getattr", "setattr", "vars", "dir", "type")):
            raise ValueError(f"The name '{node.id}' isn't allowed.")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                raise ValueError("Names starting with an underscore aren't allowed.")
            if isinstance(node.value, ast.Name) and node.value.id == "np":
                if node.attr not in NUMPY_FUNCTIONS | NUMPY_CONSTANTS:
                    raise ValueError(f"np.{node.attr} isn't on the list of allowed NumPy functions.")
            elif node.attr not in ARRAY_METHODS:
                raise ValueError(f"The method '.{node.attr}' isn't allowed.")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id not in BUILTINS:
            raise ValueError(f"Calling '{node.func.id}' isn't allowed.")
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)) and len(node.value) > 120:
            raise ValueError("Long text constants aren't allowed.")
    return tree


def load(code):
    """Compile allow-listed code into a callable with restricted globals."""
    validate_source(code)
    scope = {"np": np, "__builtins__": dict(BUILTINS)}
    exec(compile(code, "<ai-feature>", "exec"), scope)  # noqa: S102 - source passed the allow-list above
    return scope["make_features"]


def apply(function, x, columns):
    result = np.asarray(function(np.array(x, dtype=float, copy=True), list(columns)), dtype=float)
    if result.ndim == 1:
        result = result.reshape(-1, 1)
    if result.ndim != 2 or result.shape[0] != len(x) or not 1 <= result.shape[1] <= MAX_NEW_COLUMNS:
        raise ValueError(f"make_features must return 1 to {MAX_NEW_COLUMNS} columns with one row per input row; got shape {result.shape}.")
    result[~np.isfinite(result)] = np.nan
    return result


def synthetic(stats, rows=400, seed=0):
    rng = np.random.default_rng(seed)
    columns = []
    for column in stats:
        mean, std = column.get("mean", 0.0), max(column.get("std", 1.0), 1e-6)
        values = rng.normal(mean, std, rows)
        if column.get("min", -np.inf) >= 0:
            values = np.abs(values)
        values[rng.random(rows) < max(column.get("missing", 0.0), 0.05)] = np.nan
        columns.append(values)
    return np.column_stack(columns)


def check(code, columns, stats):
    """Run the property checks. Returns a report; never raises."""
    report = {"ok": False, "checks": [], "error": None, "columns": 0}

    def passed(name):
        report["checks"].append(name)

    try:
        function = load(code)
        passed("only allowed operations")
        sample = synthetic(stats)
        first = apply(function, sample, columns)
        passed(f"returns {first.shape[1]} new column(s)")
        if np.isnan(first).mean() > 0.6:
            raise ValueError("Most of the new values are missing or not finite.")
        if np.all(np.nan_to_num(first) == np.nan_to_num(first)[0]):
            raise ValueError("The new columns are constant.")
        passed("values are mostly finite and vary")
        if not np.array_equal(first, apply(function, sample, columns), equal_nan=True):
            raise ValueError("Running it twice gave different results.")
        passed("deterministic")
        rows = [0, 7, 123, len(sample) - 1]
        for row in rows:
            single = apply(function, sample[row:row + 1], columns)
            if not np.allclose(single[0], first[row], equal_nan=True, rtol=1e-9, atol=1e-12):
                raise ValueError("Each row's features must depend only on that row; this code uses other rows.")
        shuffled = np.random.default_rng(1).permutation(len(sample))
        if not np.allclose(apply(function, sample[shuffled], columns), first[shuffled], equal_nan=True, rtol=1e-9, atol=1e-12):
            raise ValueError("The result depends on row order.")
        passed("row-independent (can't see other rows or the final exam)")
        report.update(ok=True, columns=int(first.shape[1]))
    except Exception as error:  # noqa: BLE001 - every failure becomes a readable rejection
        report["error"] = f"{type(error).__name__}: {error}"[:400]
    return report


def fingerprint(code):
    return hashlib.sha256(code.encode()).hexdigest()


def check_cli():
    request = json.loads(sys.stdin.read())
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    except (ImportError, ValueError, OSError):
        pass
    json.dump(check(request["code"], request["columns"], request["stats"]), sys.stdout)
