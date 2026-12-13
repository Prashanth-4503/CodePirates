"""Reproduce development calibration and compare frozen gates on independent prompts."""
import argparse
import json
from collections import Counter
from pathlib import Path

from .calibration import classify, features, probability
from .intelligence import laya_predict
from .laya_checks import CHECKS, interpret, questions


def collect(dataset):
    for index, row in enumerate(json.loads(Path("tests", "laya_" + dataset + ".json").read_text())):
        phase, text, labels = row if len(row) == 3 else ("build" if index < 10 else "followup", *row)
        keys = list(CHECKS)[:4] if phase == "build" else list(CHECKS)[4:]
        assert set(labels) <= set(keys)
        yield [dataset, index, text, labels, laya_predict(text, questions(keys))]


def rows(data):
    for dataset, index, text, labels, answers in data:
        for key, answer in answers.items():
            if not interpret(answer):
                raise ValueError("Malformed Laya output")
            yield (dataset, index, text, key, key in labels, answer)


def fit(train):
    samples = []
    for dataset, _, text, key, positive, answer in train:
        if dataset not in ("samples", "holdout"):
            raise ValueError("Independent test prompts cannot be used for calibration")
        samples.append((features(text, key, answer["probabilities"]["present"]), positive))
    if not samples:
        raise ValueError("Empty calibration set")
    weights = [0., 0., 0.]
    for _ in range(500):
        gradient = [0., weights[1], weights[2]]
        for x, label in samples:
            error = probability(weights, x) - label
            for i, value in enumerate(x):
                gradient[i] += error * value
        weights = [w - g / len(samples) for w, g in zip(weights, gradient)]
    return [round(w, 6) for w in weights]


def evaluate(items, weights=None, cutoff=.85):
    result = Counter()
    for _, _, text, key, label, answer in items:
        check = classify(answer, key, text, weights, cutoff) if weights else interpret(answer)
        result["total"] += 1
        if check["review"]:
            result["abstained"] += 1
        else:
            positive = check["signal"] == "present"
            result["correct" if positive == label else "incorrect"] += 1
            result["tp" if positive and label else "fp" if positive else "tn" if not label else "fn"] += 1
    return result


def calibrate(dev):
    # Validation splits are by prompt. All labels for one prompt belong together.
    folds = []
    for fold in range(5):
        train = [r for r in dev if r[1] % 5 != fold]
        test = [r for r in dev if r[1] % 5 == fold]
        folds.append((fit(train), test))
    for cutoff in (.80, .85, .90, .95, .99):
        report = sum((evaluate(test, weights, cutoff) for weights, test in folds), Counter())
        decisions = report["correct"] + report["incorrect"]
        if decisions >= 30 and report["correct"] / decisions >= .95:
            return fit(dev), cutoff, report
    raise ValueError("Calibration missed the precision or coverage floor")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fit", action="store_true", help="Fit and report development parameters only")
    args = parser.parse_args()
    if args.fit:
        dev = list(rows(row for name in ("samples", "holdout") for row in collect(name)))
        print(calibrate(dev))
    else:
        from .calibration import WEIGHTS, CUTOFF
        independent = list(rows(collect("blind")))
        print("Previous", evaluate(independent))
        print("Calibrated", evaluate(independent, WEIGHTS, CUTOFF))
