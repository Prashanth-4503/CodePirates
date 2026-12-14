"""Version 3. Deterministic alignment with the public task, independent of provider availability."""
import json
import re
from .rubric import build_levels, improvement_levels, normalize

# Common instructions are not evidence that a prompt addresses this particular problem.
_GENERIC = set("""
the and for with from using use without never avoid preserve each given function solve takes input
output returns return result produce calculate compute implement write make must only should need
have this that when then else not any are will all its can has such include test check verify value
example case edge expected empty negative non positive zero none null false true integer number float
string list array item element object argument parameter python javascript standard library time
space constant linear solution efficient code boundary invalid missing keep both task please until unless contain several one two only
""".split())
_EQUIVALENTS = {
    "tries": "attempt", "try": "attempt", "attempts": "attempt", "retries": "retry",
    "deadline": "due", "late": "overdue", "expired": "overdue", "wait": "delay",
    "timestamps": "timestamp", "delays": "delay", "qty": "quantity", "quantities": "quantity",
    "cost": "price", "amount": "total", "sum": "total", "aggregate": "total", "group": "mapping",
    "dictionary": "mapping", "map": "mapping", "dict": "mapping", "customer": "account",
    "count": "quantity", "deadlines": "due", "scheduled": "retry", "current": "now",
    "delayed": "delay", "interval": "delay", "durations": "delay",
    "past": "overdue", "amounts": "total", "prices": "price",
}


def terms(text):
    words = re.findall(r"[^\W\d_]{3,}", normalize(re.sub(r"([a-z])([A-Z])", r"\1 \2", text)))
    roots = {_EQUIVALENTS.get(w, w[:-1] if w.endswith("s") and not w.endswith("ss") else w) for w in words}
    return roots - _GENERIC


def anchors(challenge):
    # Never derive signals from a hidden case, solution or mutation.
    brief = " ".join(str(challenge.get(k, "")) for k in ("title", "description"))
    return terms(brief) | terms(" ".join(c["name"] for c in challenge["cases"] if not c["hidden"]))


def example_status(text, challenge):
    """Only check unambiguous public input → scalar output claims. Unknown examples stay neutral."""
    compact = re.sub(r"\s+", "", text)
    matched = False
    for case in challenge["cases"]:
        if case["hidden"] or isinstance(case["expected"], (dict, list, str)):
            continue
        args = json.dumps(case["args"], separators=(",", ":"), ensure_ascii=False).casefold()
        forms = {args, "(" + args[1:-1] + ")"}
        if len(case["args"]) == 1 and isinstance(case["args"][0], list):
            forms.add(args[1:-1])
        for form in forms:
            for claim in re.finditer(re.escape(form) + r"(?:=>|->|→|==|gives|returns?|yields?|expected)(none|null|true|false|-?\d+(?:\.\d+)?)(?![\w]|\.\d)", compact):
                try:
                    stated = json.loads(claim[1].replace("none", "null"))
                except ValueError:  # Ambiguous numbers (e.g. 00) are not conclusive.
                    continue
                expected = case["expected"]
                if isinstance(stated, bool) != isinstance(expected, bool) or stated != expected:
                    return "conflict"
                matched = True
    return "verified" if matched else None


def grounding(challenge, prompt):
    text = normalize(prompt)
    vocab = anchors(challenge)
    status = example_status(text, challenge)
    if status:
        return status
    if not vocab:
        return "limited"
    # A title pasted before an unrelated question is insufficient.
    title = normalize(challenge.get("title", ""))
    body = text.removeprefix(title).lstrip(" :-") if title else text
    words = terms(body)
    hits = words & vocab
    if not hits:
        # Do not reject a terse algorithm or a valid paraphrase solely for low lexical overlap.
        return "unrelated" if len(words) >= 2 and sum(build_levels(text).values()) >= 4 else "limited"
    if len(hits) == 1 and len(vocab) >= 3:
        return "limited"
    return "aligned"


def quality(challenge, prompt):
    text = normalize(prompt)
    levels = build_levels(prompt)
    if not text:
        return levels, {}
    status = grounding(challenge, text)
    reasons = {}
    if status == "unrelated":
        return ({key: 0 for key in levels},
                {key: "The prompt does not identify the assigned task or a public example." for key in levels})
    if status == "limited":
        for key, value in levels.items():
            if value == 2:
                levels[key] = 1
                reasons[key] = "Partial credit. Connect this instruction to the task’s inputs or a public example."
    if status == "conflict":
        levels.update(contract=min(1, levels["contract"]), examples=0, verification=min(1, levels["verification"]))
        for key in ("contract", "examples", "verification"):
            reasons[key] = "The stated result conflicts with a public test. Check the input and expected output."
    if status == "aligned" and re.search(r"\([^()]+\)\s*(?:gives|returns?|yields?|→|->|=>)\s*(?:-?\d|none|null)", text):
        # A concrete example can qualify even when the input is new.
        levels["examples"] = 2
        if re.search(r"\b(?:calculate|compute|return|produce|implement|solve|output|find)\b", text):
            levels["contract"] = 2
    if status == "verified":
        levels["examples"] = 2
        if re.search(r"\b(?:assert|verify|test|check)\b", text):
            levels["verification"] = 2
        if re.search(r"\b(?:calculate|compute|return|produce|implement|solve|output|find)\b", text):
            levels["contract"] = 2
    return levels, reasons


def followup(challenge, turn):
    levels = improvement_levels(turn)
    # Attached, revision-matched failures establish context without restating the brief.
    if levels["evidence"] == 2:
        return levels
    text = turn["prompt"]
    if turn.get("stage") == "debug" and re.search(r"\b(adapter|postprocess)\b", normalize(text)):
        return levels
    if grounding(challenge, text) == "unrelated" or (not turn.get("evidence") and
            len(terms(text)) >= 3 and anchors(challenge) and not terms(text) & anchors(challenge)):
        return dict(evidence=0, focus=0)
    return levels
