"""Trusted experiment worker. Its only input is a validated experiment configuration."""

import json
import sys
import time

import numpy as np

from .protocol import Config, DATASET, SEEDS, TASKS


def split_indices(labels, task, seed):
    group, classes, _ = TASKS[task]
    result = {"train": [], "validation": [], "test": []}
    for label in classes:
        indices = np.random.default_rng(131 + label).permutation(np.flatnonzero(labels == label))
        if group != "comparison":
            research, development, holdout = np.split(indices, [len(indices) * 55 // 100, len(indices) * 75 // 100])
            indices = {"research": research, "development": development, "holdout": holdout}[group]
        test_count = len(indices) // 4
        test, pool = indices[:test_count], indices[test_count:]
        pool = np.random.default_rng(seed + 1000 * label).permutation(pool)
        validation_count = len(pool) // 4
        result["test"].extend(test.tolist())
        result["validation"].extend(pool[:validation_count].tolist())
        result["train"].extend(pool[validation_count:].tolist())
    return result


def translate(image, dy, dx):
    height, width = image.shape
    target = np.zeros_like(image)
    top, bottom = max(dy, 0), min(height + dy, height)
    left, right = max(dx, 0), min(width + dx, width)
    target[top:bottom, left:right] = image[top-dy:bottom-dy, left-dx:right-dx]
    return target


def evaluation_images(images, indices, transform):
    batch = images[indices]
    if transform == "dim":
        return batch * 0.55
    if transform == "shift":
        return np.stack([
            translate(image, 0, 1 if index % 2 else -1)
            for image, index in zip(batch, indices)
        ])
    if transform == "noise":
        rng = np.random.default_rng(712)
        offsets = rng.normal(0, 0.12, size=images.shape)
        return np.clip(batch + offsets[indices], 0, 1)
    return batch


def features(images, mode):
    if mode == "centered":
        grid = np.arange(8)
        centered = []
        for image in images:
            mass = max(image.sum(), 1e-12)
            if image.any():
                y = np.sum(image.sum(axis=1) * grid) / mass
                x = np.sum(image.sum(axis=0) * grid) / mass
                image = translate(image, round(3.5 - y), round(3.5 - x))
            centered.append(image)
        images = np.stack(centered)
    if mode == "contrast":
        images = images / np.maximum(images.mean((1, 2), keepdims=True), 1e-9)
    if mode == "smoothed":
        padded = np.pad(images, ((0, 0), (1, 1), (1, 1)))
        images = (4 * images + padded[:, :8, 1:9] + padded[:, 2:, 1:9]
                  + padded[:, 1:9, :8] + padded[:, 1:9, 2:]) / 8
    flat = images.reshape(len(images), 64)
    if mode in ("edges", "pixel_edges"):
        dy, dx = np.gradient(images, axis=(1, 2))
        edges = np.hypot(dy, dx).reshape(len(images), 64)
        return edges if mode == "edges" else np.column_stack((flat, edges))
    return flat


def distances(left, right):
    return (left * left).sum(axis=1)[:, None] + (right * right).sum(axis=1) - 2 * left @ right.T


def ridge_weights(x, y, ridge):
    return np.linalg.solve(x.T @ x + ridge * np.eye(x.shape[1]), x.T @ y)


def neighbor_votes(labels, indices, classes):
    return (labels[indices, None] == classes).sum(axis=1)


def train(x, y, config, *, pairwise=distances, solve=ridge_weights, vote=neighbor_votes):
    classes = np.unique(y)
    if config.classifier == "centroid":
        centers = np.stack([x[y == label].mean(axis=0) for label in classes])
        return lambda samples: classes[pairwise(samples, centers).argmin(axis=1)]
    if config.classifier == "ridge":
        mean = x.mean(axis=0)
        x = x - mean
        targets = (y[:, None] == classes).astype(float)
        bias = targets.mean(axis=0)
        weights = solve(x, targets - bias, config.ridge)
        return lambda samples: classes[((samples - mean) @ weights + bias).argmax(axis=1)]

    def predict(samples):
        nearest = np.argsort(pairwise(samples, x).round(12), axis=1, kind="stable")[:, :config.neighbors]
        votes = vote(y, nearest, classes)
        return classes[votes.argmax(axis=1)]

    return predict


def run(config, task, split, seeds):
    raw = np.loadtxt(DATASET, delimiter=",", dtype=np.int16)
    images = raw[:, :-1].reshape(-1, 8, 8) / 16.0
    labels = raw[:, -1]
    trials = []
    for seed in seeds:
        indices = split_indices(labels, task, seed)
        training, evaluation = indices["train"], indices[split]
        observed = evaluation_images(images, evaluation, TASKS[task][2])
        start_cpu = time.process_time()
        predict = train(features(images[training], config.feature), labels[training], config)
        fit_cpu = time.process_time() - start_cpu
        predictions = predict(features(observed, config.feature))
        trials.append({
            "seed": seed, "training_rows": training, "evaluation_rows": evaluation,
            "predictions": predictions.tolist(), "fit_cpu_seconds": fit_cpu,
            "total_cpu_seconds": time.process_time() - start_cpu,
        })
    return trials


def main():
    request = json.load(sys.stdin)
    config = Config(**request["config"])
    task, split, seeds = request["task"], request["split"], tuple(request["seeds"])
    if task not in TASKS or split not in ("validation", "test") or not seeds or not set(seeds) <= set(SEEDS):
        raise ValueError("Invalid experiment protocol.")
    json.dump(run(config, task, split, seeds), sys.stdout, allow_nan=False)


if __name__ == "__main__":
    main()
