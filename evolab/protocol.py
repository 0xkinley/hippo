"""Shared research protocol and the experiment configuration schema."""

from dataclasses import dataclass, replace
from pathlib import Path

DATASET = Path(__file__).parent / "data" / "digits.csv.gz"
SEEDS = (17, 43, 79)
FEATURES = ("pixels", "centered", "contrast", "smoothed", "edges", "pixel_edges")
CLASSIFIERS = ("centroid", "knn", "ridge")
TASKS = {
    "digits": ("research", tuple(range(10)), "clean"),
    "rounded": ("development", (0, 3, 5, 6, 8, 9), "shift"),
    "angular": ("development", (1, 2, 4, 7), "noise"),
    "low-contrast": ("holdout", (0, 1, 2, 3, 4), "dim"),
    "translated": ("holdout", (5, 6, 7, 8, 9), "shift"),
    "noisy": ("holdout", tuple(range(10)), "noise"),
    "new-writer-digits": ("comparison", tuple(range(10)), "clean"),
    "fashion-clothing": ("comparison", (0, 1, 2, 3, 4, 6), "clean"),
    "fashion-footwear-bags": ("comparison", (5, 7, 8, 9), "clean"),
}
DEV_TASKS = ("rounded", "angular")
HOLDOUT_TASKS = ("low-contrast", "translated", "noisy")


@dataclass(frozen=True)
class Config:
    feature: str = "pixels"
    classifier: str = "centroid"
    neighbors: int = 3
    ridge: float = 0.1

    def __post_init__(self):
        if self.feature not in FEATURES or self.classifier not in CLASSIFIERS:
            raise ValueError("Unknown feature or classifier.")
        if type(self.neighbors) is not int or self.neighbors not in (1, 3, 5, 7, 11):
            raise ValueError("Neighbors must be one of 1, 3, 5, 7 or 11.")
        if type(self.ridge) not in (int, float) or self.ridge not in (0.01, 0.1, 1.0, 10.0):
            raise ValueError("Ridge must be one of 0.01, 0.1, 1 or 10.")
        if self.classifier != "knn" and self.neighbors != 3:
            raise ValueError("Only kNN accepts a neighbor intervention.")
        if self.classifier != "ridge" and self.ridge != 0.1:
            raise ValueError("Only ridge accepts a regularization intervention.")

    @property
    def label(self):
        name = {"centroid": "Nearest centroid", "knn": f"kNN (k={self.neighbors})",
                "ridge": f"Ridge (λ={self.ridge:g})"}[self.classifier]
        return f"{name} · {self.feature.replace('_', ' ')}"


BASELINE = Config()

SOURCES = {
    "digits": {
        "title": "Optical Recognition of Handwritten Digits",
        "url": "https://doi.org/10.24432/C50P49",
        "note": "Provenance for the 8 × 8 handwritten-digit images.",
    },
    "knn": {
        "title": "Nearest Neighbor Pattern Classification",
        "url": "https://doi.org/10.1109/TIT.1967.1053964",
        "note": "Motivates testing local neighbors in place of class averages.",
    },
    "ridge": {
        "title": "Ridge Regression: Biased Estimation for Nonorthogonal Problems",
        "url": "https://doi.org/10.1080/00401706.1970.10488634",
        "note": "Motivates regularizing the least-squares classifier.",
    },
    "edges": {
        "title": "Histograms of Oriented Gradients for Human Detection",
        "url": "https://doi.org/10.1109/CVPR.2005.177",
        "note": "Motivates gradient features. EvoLab uses simple pixel gradients.",
    },
}


def neighboring_configs(config):
    for feature in FEATURES:
        if feature != config.feature:
            yield replace(config, feature=feature), "feature"
    if config.classifier == "centroid":
        for classifier in ("knn", "ridge"):
            yield replace(config, classifier=classifier), "classifier"
    if config.classifier == "knn":
        for neighbors in (1, 5, 7, 11, 3):
            if neighbors != config.neighbors:
                yield replace(config, neighbors=neighbors), "neighbors"
    if config.classifier == "ridge":
        for ridge in (0.01, 1.0, 10.0, 0.1):
            if ridge != config.ridge:
                yield replace(config, ridge=ridge), "ridge"


def hypothesis(config, intervention):
    if intervention == "baseline":
        return "Measure the original nearest-centroid classifier on raw pixels.", "digits"
    if intervention == "classifier":
        text = {
            "knn": "Nearby examples will retain handwriting variation that class averages lose.",
            "ridge": "Regularized linear weights will distinguish similar digits more accurately.",
        }[config.classifier]
        return text, config.classifier
    if intervention == "neighbors":
        return f"Voting among {config.neighbors} neighbors will improve the parent classifier.", "knn"
    if intervention == "ridge":
        return f"A penalty of {config.ridge:g} will improve the parent classifier’s generalization.", "ridge"
    text = {
        "centered": "Centering the ink will reduce sensitivity to digit placement.",
        "contrast": "Normalizing total ink will reduce sensitivity to stroke intensity.",
        "smoothed": "Smoothing adjacent pixels will reduce high-frequency noise.",
        "edges": "Local gradients will distinguish digits with similar intensities.",
        "pixel_edges": "Adding local gradients will preserve shape and intensity cues.",
        "pixels": "Removing preprocessing will retain useful raw pixel information.",
    }[config.feature]
    return text, "edges" if "edges" in config.feature else "digits"
