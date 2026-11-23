"""Container entry point for one training seed. Only training labels arrive on stdin."""

import json
import sys
import time

import numpy as np

from .protocol import Config
from .worker import train


def main():
    request = json.load(sys.stdin)
    config = Config(**request["config"])
    training = np.asarray(request["training"], dtype=np.float64)
    labels = np.asarray(request["labels"], dtype=np.int16)
    evaluation = np.asarray(request["evaluation"], dtype=np.float64)
    start = time.process_time()
    code = request.get("code")
    if code is None:
        predict = train(training, labels, config)
    else:
        namespace = {"__name__": "generated_estimator", "np": np}
        exec(compile(code, "generated_estimator.py", "exec"), namespace)
        predict = namespace["fit"](training, labels, config.classifier, config.neighbors, config.ridge)
    fit_seconds = time.process_time() - start
    predictions = np.asarray(predict(evaluation))
    if predictions.shape != (len(evaluation),) or predictions.dtype.kind not in "iu":
        raise ValueError("Estimator must return one integer class per evaluation input.")
    json.dump({
        "predictions": predictions.tolist(),
        "fit_cpu_seconds": fit_seconds,
        "total_cpu_seconds": time.process_time() - start,
    }, sys.stdout, allow_nan=False)


if __name__ == "__main__":
    main()
