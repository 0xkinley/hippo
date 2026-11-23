"""Isolated worker for tabular experiments.

It receives training rows with labels and evaluation rows without labels, fits one
validated configuration, and prints the evaluation score matrix as JSON.
"""

import json
import sys

import numpy as np

from .tabular_models import fit_predict, prepare


def main():
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (120, 120))
    except (ImportError, ValueError, OSError):
        pass
    request = json.loads(sys.stdin.readline())
    arrays = np.load(request["arrays"])
    train_x, evaluation_x, missing = arrays["train_x"].copy(), arrays["eval_x"].copy(), arrays["missing"]
    if request["config"].get("features"):
        from .feature_sandbox import apply, load

        extra_train, extra_eval = [], []
        for identifier in request["config"]["features"]:
            function = load(request["feature_code"][identifier])
            extra_train.append(apply(function, arrays["train_x"], request["columns"]))
            extra_eval.append(apply(function, arrays["eval_x"], request["columns"]))
        new_train, new_eval = np.hstack(extra_train), np.hstack(extra_eval)
        train_x, evaluation_x = np.hstack([train_x, new_train]), np.hstack([evaluation_x, new_eval])
        missing = np.concatenate([missing, np.isnan(new_train).mean(axis=0)])
    train_x, evaluation_x = prepare(train_x, evaluation_x, request["config"], missing)
    scores = fit_predict(train_x, arrays["train_y"], evaluation_x, request["config"], arrays["classes"])
    json.dump({"scores": scores.tolist()}, sys.stdout)


if __name__ == "__main__":
    main()
