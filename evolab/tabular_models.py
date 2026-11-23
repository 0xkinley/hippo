"""Deterministic NumPy models and metrics for tabular research studies.

The worker process uses these to fit on training rows and score evaluation rows it
receives without labels. Scoring happens on the host.
"""

import numpy as np

MODELS = ("logistic", "ridge", "knn", "centroid")


def prepare(train, evaluation, config, missing_share):
    """Impute, transform and scale features using training statistics only."""
    keep = np.ones(train.shape[1], dtype=bool)
    if config.get("drop_sparse"):
        keep &= missing_share <= 0.5
    train, evaluation = train[:, keep], evaluation[:, keep]
    medians = np.nanmedian(np.where(np.isnan(train).all(axis=0), 0.0, train), axis=0)
    medians = np.where(np.isnan(medians), 0.0, medians)
    flags_train, flags_eval = np.isnan(train), np.isnan(evaluation)
    train = np.where(flags_train, medians, train)
    evaluation = np.where(flags_eval, medians, evaluation)
    if config.get("log"):
        skewed = (train.min(axis=0) >= 0) & (np.abs(_skew(train)) > 1.0)
        train[:, skewed] = np.log1p(train[:, skewed])
        evaluation[:, skewed] = np.log1p(np.clip(evaluation[:, skewed], 0, None))
    if config.get("flags"):
        informative = flags_train.any(axis=0)
        train = np.hstack([train, flags_train[:, informative].astype(float)])
        evaluation = np.hstack([evaluation, flags_eval[:, informative].astype(float)])
    if config.get("scale", True):
        mean, std = train.mean(axis=0), train.std(axis=0)
        std = np.where(std < 1e-12, 1.0, std)
        train, evaluation = (train - mean) / std, (evaluation - mean) / std
    return train, evaluation


def _skew(values):
    centered = values - values.mean(axis=0)
    std = values.std(axis=0)
    std = np.where(std < 1e-12, 1.0, std)
    return (centered ** 3).mean(axis=0) / std ** 3


def _logistic(x, y, l2, iterations=30):
    x = np.hstack([np.ones((len(x), 1)), x])
    weights = np.zeros(x.shape[1])
    penalty = np.full(x.shape[1], l2)
    penalty[0] = 0.0
    for _ in range(iterations):
        p = 1.0 / (1.0 + np.exp(-np.clip(x @ weights, -30, 30)))
        gradient = x.T @ (p - y) + penalty * weights
        hessian = (x * (p * (1 - p))[:, None]).T @ x + np.diag(penalty + 1e-8)
        step = np.linalg.solve(hessian, gradient)
        weights -= step
        if np.abs(step).max() < 1e-8:
            break
    return weights


def fit_predict(train_x, train_y, eval_x, config, classes):
    """Return a score matrix (rows x classes) for the evaluation rows."""
    model = config["model"]
    onehot = (train_y[:, None] == classes[None, :]).astype(float)
    if model == "logistic":
        columns = []
        for index in range(len(classes) if len(classes) > 2 else 1):
            target = onehot[:, index if len(classes) > 2 else 1]
            weights = _logistic(train_x, target, config.get("l2", 1.0))
            columns.append(np.hstack([np.ones((len(eval_x), 1)), eval_x]) @ weights)
        scores = np.column_stack(columns)
        return np.column_stack([-scores[:, 0], scores[:, 0]]) if len(classes) == 2 else scores
    if model == "ridge":
        x = np.hstack([np.ones((len(train_x), 1)), train_x])
        penalty = np.eye(x.shape[1]) * config.get("l2", 1.0)
        penalty[0, 0] = 0.0
        weights = np.linalg.solve(x.T @ x + penalty, x.T @ (2 * onehot - 1))
        return np.hstack([np.ones((len(eval_x), 1)), eval_x]) @ weights
    if model == "centroid":
        centroids = np.stack([train_x[train_y == label].mean(axis=0) for label in classes])
        return -((eval_x[:, None, :] - centroids[None, :, :]) ** 2).sum(axis=2)
    if model == "knn":
        k = int(config.get("k", 15))
        scores = np.zeros((len(eval_x), len(classes)))
        train_norm = (train_x ** 2).sum(axis=1)
        for start in range(0, len(eval_x), 512):
            block = eval_x[start:start + 512]
            distance = (block ** 2).sum(axis=1)[:, None] + train_norm[None, :] - 2 * block @ train_x.T
            nearest = np.argsort(distance, axis=1, kind="stable")[:, :k]
            votes = onehot[nearest].sum(axis=1) / k
            scores[start:start + 512] = votes + 1e-6 * (-np.sort(distance, axis=1)[:, :1])
        return scores
    raise ValueError(f"Unknown model {model!r}.")


def auroc(labels, scores):
    """Area under the ROC curve for a binary outcome, with tied scores averaged."""
    labels = np.asarray(labels).astype(bool)
    positives, negatives = labels.sum(), (~labels).sum()
    if positives == 0 or negatives == 0:
        return float("nan")
    order = np.argsort(scores, kind="mergesort")
    ranks = np.empty(len(scores))
    sorted_scores = np.asarray(scores)[order]
    start = 0
    while start < len(scores):
        end = start
        while end + 1 < len(scores) and sorted_scores[end + 1] == sorted_scores[start]:
            end += 1
        ranks[order[start:end + 1]] = (start + end) / 2 + 1
        start = end + 1
    return float((ranks[labels].sum() - positives * (positives + 1) / 2) / (positives * negatives))


def balanced_accuracy(labels, predicted, classes):
    recalls = [np.mean(predicted[labels == label] == label) for label in classes if (labels == label).any()]
    return float(np.mean(recalls))


def score(metric, labels, matrix, classes):
    if metric == "auroc":
        return auroc(labels == classes[1], matrix[:, 1] - matrix[:, 0])
    return balanced_accuracy(labels, classes[np.argmax(matrix, axis=1)], classes)
