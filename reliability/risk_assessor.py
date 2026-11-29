import difflib
import keyword
import re
from typing import Dict, List, Set

# Minimum line-level similarity between original and fixed code before we
# consider the fix an over-edit (0.0 = everything changed, 1.0 = identical).
OVER_EDIT_SIMILARITY = 0.5

_CALL_RE = re.compile(r"\b([A-Za-z_][\w.]*)\s*\(")


def _called_names(code: str) -> Set[str]:
    """Names that appear in call position, e.g. print(, logging.info(, open(."""
    return {name for name in _CALL_RE.findall(code) if not keyword.iskeyword(name)}


def assess_risk(
    original_code: str,
    fixed_code: str,
    issues: List[Dict[str, str]],
) -> Dict[str, object]:
    """
    Simple, explicit risk assessment used as a guardrail layer.

    Returns a dict with:
    - score: int from 0 to 100
    - level: "low" | "medium" | "high"
    - reasons: list of strings explaining deductions
    - should_autofix: bool
    """

    reasons: List[str] = []
    score = 100

    if not fixed_code.strip():
        return {
            "score": 0,
            "level": "high",
            "reasons": ["No fix was produced."],
            "should_autofix": False,
        }

    original_lines = original_code.strip().splitlines()
    fixed_lines = fixed_code.strip().splitlines()

    # ----------------------------
    # Issue severity based risk
    # ----------------------------
    for issue in issues:
        severity = str(issue.get("severity", "")).lower()

        if severity == "high":
            score -= 40
            reasons.append("High severity issue detected.")
        elif severity == "medium":
            score -= 20
            reasons.append("Medium severity issue detected.")
        elif severity == "low":
            score -= 5
            reasons.append("Low severity issue detected.")

    # ----------------------------
    # Structural change checks
    # ----------------------------
    if len(fixed_lines) < len(original_lines) * 0.5:
        score -= 20
        reasons.append("Fixed code is much shorter than original.")

    if "return" in original_code and "return" not in fixed_code:
        score -= 30
        reasons.append("Return statements may have been removed.")

    if "except:" in original_code and "except:" not in fixed_code:
        # This is usually good, but still risky.
        score -= 5
        reasons.append("Bare except was modified, verify correctness.")

    # Part 3 - new risk signal: the fix calls functions the original never called.
    # Example: print("Hello", name) -> logging.info("Hello", name) looks like a
    # "style" fix but changes runtime behavior (and here raises a formatting error).
    new_calls = sorted(_called_names(fixed_code) - _called_names(original_code))
    if new_calls:
        score -= 25
        reasons.append(f"Fix introduces new function calls ({', '.join(new_calls)}); runtime behavior may change.")

    # Part 4 - over-editing guardrail: a "minimal" fix should keep most lines intact.
    similarity = difflib.SequenceMatcher(None, original_lines, fixed_lines).ratio()
    over_edited = similarity < OVER_EDIT_SIMILARITY
    if over_edited:
        score -= 30
        reasons.append(
            f"Fix rewrites too much of the code (line similarity {similarity:.0%} < {OVER_EDIT_SIMILARITY:.0%}); possible over-editing."
        )

    # ----------------------------
    # Clamp score
    # ----------------------------
    score = max(0, min(100, score))

    # ----------------------------
    # Risk level
    # ----------------------------
    if score >= 75:
        level = "low"
    elif score >= 40:
        level = "medium"
    else:
        level = "high"

    # ----------------------------
    # Auto-fix policy
    # ----------------------------
    # An over-edited fix always needs a human, whatever the score says.
    should_autofix = level == "low" and not over_edited

    if not reasons:
        reasons.append("No significant risks detected.")

    return {
        "score": score,
        "level": level,
        "reasons": reasons,
        "should_autofix": should_autofix,
    }
