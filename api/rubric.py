"""Version 2 base prompt evidence. No model, timing or token-count dependency."""
import json
import re
import unicodedata

VERSION = 3


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def build_levels(prompt):
    text = normalize(prompt)
    # A list of criterion names is not an instruction.
    terms = set(re.findall(r"\w+", text)) - set(
        "solve function input inputs output outputs return returns test tests verify expected "
        "example examples edge case cases constraint constraints use python javascript must only "
        "assert check verify validation empty zero negative boundary testcases improve fix".split())
    if not terms:
        return dict(contract=0, constraints=0, examples=0, verification=0)
    def has(pattern):
        return bool(re.search(pattern, text))

    output = has(r"\b(?:returns?|outputs?|produce|yields?|compute|calculate|emit)\b\s+[^,;. ]|(?:=>|->)\s*\S")
    interface = has(r"\b(?:solve\s*\(|function\b|inputs?\b|arguments?\b|parameters?\b|given\b|takes?\b|receives?\b)")
    # Allow a behavioral condition in place of repeating the function signature.
    condition = has(r"\b(?:if|when|unless|for each)\s+\w+")
    constraint = has(r"\b(?:must|only|use|avoid|without|preserve|keep|never|do not|don't)\s+\S")
    specific = has(r"\bo\s*\([^)]{1,28}\)|\b(?:linear|constant) (?:time|space|memory)\b|\bin.place\b|"
                   r"\b(?:standard library only|no (?:imports?|dependencies|recursion|mutation))\b|"
                   r"\b(?:without|avoid|never|preserve|keep|do not|don't)\s+(?:the |any )?\w{3,}|"
                   r"\b(?:use|only|must)\b.{0,50}\b(?:python|javascript|library|libraries|integers?|round|sort|memory|space|time|stable|imports?)\b")
    edge = r"\b(?:examples?|edge cases?|zero|empty|boundary|negative|exhausted|overdue|duplicates?|missing|null|none|invalid|out of range)\b|\[\s*\]|(?:==|is)\s*0\b"
    outcome = r"\b(?:expect(?:ed|s)?|returns?|outputs?|yields?|produces?)\b\s+\S|=>|->|=="
    # An output literal alone (e.g. "return None") does not describe the input.
    conditions = re.sub(r"\b(?:returns?|outputs?|expect(?:ed|s)?)\s+(?:none|null|zero|\[\s*\])", "return VALUE", text)
    paired = any(re.search(edge, clause) and re.search(outcome, clause)
                 for clause in re.split(r"[.;!?]", conditions))
    mapping = has(r"(?:\)|\]|\d)\s*(?:=>|->|==)\s*\S")
    validation = re.sub(r"\b(?:skip|don't|do not|no|without) (?:the |any )?(?:tests?|testing|verification|verify|checks?|assertions?)\b", "", text)
    requests = re.findall(r"\b(?:tests?|verify|assert|validate|check)\b([^.;!?]{0,120})", validation)
    procedure = any(re.search(edge + r"|\d|==|\b(?:against|with|using|that|for each)\s+\w+", part) for part in requests)
    return dict(contract=2 if output and (interface or condition) else int(interface or output),
                constraints=2 if specific else int(constraint),
                examples=2 if paired or mapping else int(bool(re.search(edge, conditions))),
                verification=2 if procedure else int(bool(requests)))


def mentions(text, value):
    literal = normalize(json.dumps(value, ensure_ascii=False))
    aliases = {"null": ("null", "none"), "0": ("0", "zero"), "[]": ("[]", "empty list", "empty array")}
    return any(re.search(r"(?<![\w.])" + re.escape(word) + r"(?!\w|\.\d)", text)
               for word in aliases.get(literal, (literal,)))


def improvement_levels(turn):
    text = normalize(turn["prompt"])
    grounded = False
    reported = re.search(r"\b(?:fail(?:ed|ing|ure|s)?|actual|instead|mismatch|unexpected|regression|got|observed|wrong|incorrect|error)\b", text)
    for case in turn.get("evidence", []):
        if case.get("revision_id") != turn.get("revision_id") or not case.get("run_id"):
            continue
        expected = mentions(text, case.get("expected"))
        actual = mentions(text, case.get("actual")) if not case.get("error") else "error" in text
        named = bool(case.get("name")) and normalize(case["name"]) in text
        # Do not reward an explicitly reversed expected/actual pair.
        expectation = re.search(r"\b(?:expected|instead of|should (?:be|return))\s+([^,;.]{1,50})", text)
        if expectation and not mentions(expectation[1], case.get("expected")):
            continue
        if reported and ((expected and actual) or (named and expected)):
            grounded = True
    change = re.search(r"\b(?:fix|change|replace|return|handle|modify|update|investigate|adjust|repair|guard|remove|use|skip|treat|preserve)\s+([^.;!?]+)", text)
    target = change and re.search(r"\b(?!it\b|this\b|that\b|the\b|bug\b|please\b|problem\b|only\b|code\b)\w{3,}\b|\d", change[1])
    preserve = re.search(r"\b(?:keep|preserve|only|unchanged|still|verify|assert|re-?run)\b\s+\w+|\bunchanged\b", text)
    return dict(evidence=2 if grounded else int(bool(reported and len(text.split()) >= 4)),
                focus=2 if target and preserve and len(text.split()) >= 6 else int(bool(target)))


def select(turns, evaluate=improvement_levels):
    first = next((turn for turn in turns if turn.get("stage", "build") == "build"), {})
    seen = set()
    best, rating = {}, (0, 0, 0)
    for turn in turns:
        key = " ".join(re.findall(r"\w+", normalize(turn["prompt"])))
        if not key or key in seen:
            continue
        seen.add(key)
        if turn is first:
            continue
        scores = evaluate(turn)
        rank = (sum(scores.values()), scores["evidence"], int(turn.get("stage") == "debug"))
        if rank > rating:
            best, rating = turn, rank
    return first, best
