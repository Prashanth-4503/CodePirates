"""Independent evidence checks. Neither the expected grade nor the task solution goes to Laya."""

CHECKS = {
    "contract": ("Describes input or output behavior", "No interface or output described"),
    "constraints": ("Specifies a restriction on implementation", "No implementation restriction"),
    "examples": ("Names an example or a specific edge case", "No example or edge case"),
    "verification": ("Asks for tests or verification", "Does not ask for tests"),
    "evidence": ("Reports a failure or incorrect result", "No observed failure described"),
    "focus": ("Requests a specific code change", "No specific change requested"),
}


def questions(keys):
    return {key: {"type": "choice", "instructions": "Classify the author's request.",
                  "criteria": dict(zip(("present", "absent"), CHECKS[key]))} for key in keys}


def interpret(answer):
    if not isinstance(answer, dict):
        return None
    choice = answer.get("choice")
    probs = answer.get("probabilities")
    if choice not in ("present", "absent") or not isinstance(probs, dict):
        return None
    values = [probs.get(label) for label in ("present", "absent")]
    if any(type(p) not in (int, float) or not 0 <= p <= 1 for p in values):
        return None
    if abs(sum(values) - 1) > 0.002 or probs[choice] != max(values):
        return None
    uncertain = (answer.get("abstain") or answer.get("unbound") or answer.get("route", "auto") != "auto"
                 or probs[choice] < 0.85)
    return dict(signal=choice, confidence=round(probs[choice], 3), review=bool(uncertain))
