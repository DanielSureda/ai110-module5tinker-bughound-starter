"""
Tests for the guardrails added during the Tinker.

All tests run offline: they use small MockClient subclasses that return
scripted "model" output, so they never touch the Gemini quota.
"""
import json

from bughound_agent import BugHoundAgent
from llm_client import MockClient
from reliability.risk_assessor import assess_risk


class ScriptedClient(MockClient):
    """MockClient that returns fixed analyzer JSON and a fixed rewrite."""

    def __init__(self, analyzer_output: str, fixer_output: str):
        self.analyzer_output = analyzer_output
        self.fixer_output = fixer_output

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        if "Return ONLY valid JSON" in system_prompt:
            return self.analyzer_output
        return self.fixer_output


# ---------------------------------------------------------------------------
# Part 2: severity validation in the analysis step
# ---------------------------------------------------------------------------
def test_invalid_severity_from_llm_falls_back_to_heuristics():
    code = "def f():\n    print('hi')\n    return True\n"
    # "Critical" is not a severity the risk assessor understands -> 0 penalty.
    bad_json = json.dumps([{"type": "Bug", "severity": "Critical", "msg": "something bad"}])
    agent = BugHoundAgent(client=ScriptedClient(bad_json, code))

    result = agent.run(code)

    assert all(i["severity"] in ("Low", "Medium", "High") for i in result["issues"])
    assert any(i["type"] == "Code Quality" for i in result["issues"])  # heuristic issue
    assert any("invalid severity" in e["message"] for e in result["logs"])


def test_lowercase_severity_is_normalized_not_rejected():
    code = "def f():\n    print('hi')\n    return True\n"
    ok_json = json.dumps([{"type": "Style", "severity": "low", "msg": "uses print"}])
    agent = BugHoundAgent(client=ScriptedClient(ok_json, code))

    issues = agent.analyze(code)

    assert issues == [{"type": "Style", "severity": "Low", "msg": "uses print"}]


# ---------------------------------------------------------------------------
# Part 3: new risk signal for fixes that introduce new function calls
# ---------------------------------------------------------------------------
def test_print_to_logging_fix_is_not_autofixed():
    # The heuristic fixer turns print("Hello", name) into logging.info("Hello", name),
    # which raises a formatting error at runtime. It used to be auto-fixed (score 95).
    with open("sample_code/print_spam.py", encoding="utf-8") as f:
        code = f.read()

    result = BugHoundAgent(client=None).run(code)

    assert "logging.info(" in result["fixed_code"]
    assert result["risk"]["should_autofix"] is False
    assert any("new function calls" in r for r in result["risk"]["reasons"])


# ---------------------------------------------------------------------------
# Part 4: over-editing guardrail
# ---------------------------------------------------------------------------
ORIGINAL = (
    "def total(items):\n"
    "    s = 0\n"
    "    for i in items:\n"
    "        s += i\n"
    "    return s\n"
)
# Same length, still returns, no new calls, low-severity issue... but every line rewritten.
REWRITTEN = (
    "def total(values):\n"
    "    result = 0\n"
    "    for value in values:\n"
    "        result += value\n"
    "    return result\n"
)


def test_over_edited_llm_fix_is_not_autofixed():
    analyzer_json = json.dumps([{"type": "Naming", "severity": "Low", "msg": "short variable names"}])
    agent = BugHoundAgent(client=ScriptedClient(analyzer_json, REWRITTEN))

    result = agent.run(ORIGINAL)

    assert result["fixed_code"].strip() == REWRITTEN.strip()
    assert result["risk"]["should_autofix"] is False
    assert any("over-editing" in r for r in result["risk"]["reasons"])


def test_small_fix_is_not_flagged_as_over_editing():
    original = "def f():\n    try:\n        return 1\n    except:\n        return 0\n"
    fixed = "def f():\n    try:\n        return 1\n    except Exception:\n        return 0\n"

    risk = assess_risk(original, fixed, issues=[])

    assert not any("over-editing" in r for r in risk["reasons"])
