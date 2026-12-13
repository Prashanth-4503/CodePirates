"""Run with python -m api.benchmark_laya from the repository root."""
import json
from collections import Counter
from pathlib import Path
from time import monotonic

from .intelligence import laya_predict
from .laya_checks import CHECKS, interpret, questions


def measure(dataset):
    counts = Counter()
    for index, (text, labels) in enumerate(json.loads(Path("tests", dataset).read_text())):
        batch = questions(list(CHECKS)[:4] if index < 10 else list(CHECKS)[4:])
        start = monotonic()
        result = laya_predict(text, batch)
        for key in batch:
            answer = interpret(result.get(key))
            if not answer or answer["review"]:
                counts["abstained"] += 1
            elif (answer["signal"] == "present") == (key in labels):
                counts["correct"] += 1
            else:
                counts["incorrect"] += 1
        print(index + 1, round(monotonic() - start, 2), dict(counts), flush=True)


if __name__ == "__main__":
    for dataset in ("laya_samples.json", "laya_holdout.json"):
        print(dataset, flush=True)
        measure(dataset)
