"""Local evidence calibration for the bundled checkpoint. Never used to allocate points."""
import math
import re
import unicodedata

from .laya_worker import REVISION

# Separate from the scoring anchors. These features locate explicit evidence
# in the candidate's words, without the challenge, expected score or answer.
CUES = {
    "contract": r"\b(returns?|outputs?|produces?|yields?|emit|prints?|takes?|receives?|given|accepts?|inputs?)\b|=>|->",
    "constraints": r"\b(without|avoid|no|never|only|must|constant|linear|limit|in.place|do not|don't|preserve|unchanged|standard library)\b|\bo\(",
    "examples": r"\b(examples?|samples?|empty|zero|negative|boundary|duplicates?|missing|null|invalid|single|exhausted|run out|edge cases?)\b|\[\]|=>|\d",
    "verification": r"\b(test|tests|verify|check|validate|assert|confirm|testing|cover|prove|demonstrate)\b",
    "evidence": r"\b(fail(?:s|ure|ed|ing)?|error|wrong|instead|got|actual|crash(?:es|ed)?|mismatch|expected|unexpected|exception|incorrect|breaks|broken|observed|times out)\b",
    "focus": r"\b(fix|change|add|replace|remove|switch|use|adjust|guard|handle|skip|update|modify|correct|preserve|repair|ignore|move|check|treat|sort|filter|convert|stop)\b",
}


def features(text, key, present):
    text = unicodedata.normalize("NFKC", text).casefold()
    cue = bool(re.search(CUES[key], text))
    p = max(0.01, min(0.99, present))
    return (1., math.log(p / (1 - p)), 1. if cue else -1.)


def probability(weights, values):
    return 1 / (1 + math.exp(-sum(w * x for w, x in zip(weights, values))))


def classify(answer, key, text, weights, cutoff):
    p = probability(weights, features(text, key, answer["probabilities"]["present"]))
    raw = answer["choice"]
    # Only corroborate when the original model and the calibrated decision agree.
    same = (p >= .5) == (raw == "present")
    confidence = p if raw == "present" else 1 - p
    uncertain = (not same or confidence < cutoff or answer.get("abstain") or
                 answer.get("unbound") or answer.get("route", "auto") != "auto")
    return dict(signal=raw, confidence=round(confidence, 3), review=bool(uncertain))


WEIGHTS = (-0.595846, 0.774971, 3.003219)
CUTOFF = .80
PROFILE = f"evidence-v1/{REVISION[:8]}"
