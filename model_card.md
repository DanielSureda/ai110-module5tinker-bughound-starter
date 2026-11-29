# BugHound Mini Model Card (Reflection)

---

## 1) What is this system?

**Name:** BugHound
**Purpose:** Analyze a Python snippet, propose a fix, and run reliability checks before deciding whether the fix can be auto-applied or needs a human.

**Intended users:** Students learning agentic workflows and AI reliability. It is a teaching tool, not a production code-review system: its analyzers only cover a few patterns, and its fixes should never be merged without reading them.

---

## 2) How does it work?

BugHound runs a five-step loop in `BugHoundAgent.run()` and logs every decision to the Agent Trace:

1. **PLAN**: logs that it will do a scan + fix proposal. This step is fixed; it does not change based on the input.
2. **ANALYZE** (`analyze`): finds issues.
   - *Heuristics* (when there is no client): regex/string checks for `print(`, bare `except:` and `TODO`.
   - *Gemini*: sends `prompts/analyzer_*.txt` and expects a JSON array of `{type, severity, msg}`. If the API call fails, the output isn't parseable JSON, or (my change) any severity is not Low/Medium/High, it **falls back to heuristics**.
3. **ACT** (`propose_fix`): if there are no issues, it returns the code unchanged. Otherwise the heuristic fixer rewrites `except:` → `except Exception as e:` and `print(` → `logging.info(`, or Gemini rewrites the whole file using `prompts/fixer_*.txt`. Code fences are stripped. Empty output or an API error falls back to the heuristic fixer.
4. **TEST** (`reliability/risk_assessor.py`): scores the fix from 0 to 100 using issue severity and structural checks, then maps the score to low/medium/high.
5. **REFLECT**: auto-apply only if `should_autofix` is true. Otherwise, recommend human review.

The "agent" is mostly deterministic code. The LLM is one tool inside it, and the rules around it can override or reject what it returns.

---

## 3) Inputs and outputs

**Inputs tested:**

| Input | Shape |
|---|---|
| `sample_code/cleanish.py` | Small function already using `logging`. Should be left alone. |
| `sample_code/print_spam.py` | Function with 3 `print` calls, one of them with two arguments. |
| `sample_code/flaky_try_except.py` | File read inside `try` / bare `except:` returning `None`. |
| `sample_code/mixed_issues.py` | `TODO` comment + `print` + division inside a bare `except:`. |
| Weird case: `# just a comment` | No code at all. |

**Outputs (heuristic mode, after my changes):**

| Input | Issues | Risk | Auto-fix |
|---|---|---|---|
| cleanish | none | low, 100 | YES (code unchanged) |
| print_spam | Code Quality / Low | medium, 70 (was low 95) | NO (was **YES**) |
| flaky_try_except | Reliability / High | medium, 55 | NO |
| mixed_issues | Low + High + Medium | high, 5 | NO |
| comment only | none | low, 100 | YES (unchanged) |

The proposed fixes were always the same two rewrites: `print(` → `logging.info(` (plus `import logging`) and a bare `except:` replaced by `except Exception as e:` with a `# [BugHound] log or handle the error` comment.

---

## 4) Reliability and safety rules

**Rule A: "Return statements may have been removed" (−30)**
- *Checks:* `"return"` appears in the original but not in the fix.
- *Why it matters:* Removing a `return` silently changes what a function gives back. That is a behavior change, not a style fix.
- *False positive:* A legitimate refactor that turns `return x` into a `yield x`, or a fix that removes a dead helper function containing the only `return`.
- *False negative:* The check is a substring test on the whole file. If the original had 3 returns and the fix deletes 2, or changes `return data` to `return None`, the word "return" is still present and nothing is flagged.

**Rule B: severity-based deductions (High −40, Medium −20, Low −5)**
- *Checks:* The severity label of each detected issue.
- *Why it matters:* Code with serious issues needs bigger fixes, and bigger fixes are riskier to auto-apply.
- *False positive:* A High issue (bare `except`) with a fix that only changes one keyword is penalized as much as a risky rewrite. The score measures the *problem*, not the *fix*.
- *False negative (found during this activity):* Any other label (`"Critical"`, `"Unknown"`, `"high "`) costs **0 points**, so an LLM that mislabels severity makes a fix look *safer*. I fixed this in the analyzer (see §8 / Part 2).

**Rule C (added): "Fix introduces new function calls" (−25)**
- *Checks:* Names in call position (`foo(`, `logging.info(`) that appear in the fix but not in the original.
- *False positive:* Adding a harmless `str(` or `len(` call.
- *False negative:* Changing the *arguments* of an existing call, or replacing a call with one that has the same name.

**Rule D (added): over-editing guardrail (−30, and blocks auto-fix)**
- *Checks:* `difflib` line similarity between original and fix is below 50%.
- *False positive:* Very short snippets, where changing 2 of 3 lines is a legitimate small fix.
- *False negative:* A fix that keeps most lines but changes one critical condition (`<` → `<=`).

---

## 5) Observed failure modes

**1. Unsafe confidence: a fix that breaks the code was auto-approved (`print_spam.py`).**
The heuristic fixer rewrote `print("Hello", name)` into `logging.info("Hello", name)`. `logging` treats the second argument as a `%`-format argument, so this raises `TypeError: not all arguments converted during string formatting` when the message is emitted. Also, without `logging.basicConfig`, INFO messages are not shown at all, so the greeting silently disappears. The original risk report was **low, 95, Auto-fix: YES**. Only a Low issue was detected, and no structural rule fired.

**2. Over-editing / destructive "fix" in "Heuristic only" mode.**
The app passes `MockClient()` in "Heuristic only" mode, not `None`. Because `MockClient` has a `complete` method, the agent treats it as an LLM: the trace says *"Using LLM analyzer"* (not "offline mode"), and the **fixer replaces the entire file** with `# MockClient: no rewrite available in offline mode.` The risk scorer correctly said NO, but the UI still shows that one-line comment as the "Proposed fix" with a diff deleting everything.

**3. Missed issue (`mixed_issues.py`).**
`return x / y` inside `except: return 0` hides a `ZeroDivisionError` and returns a misleading `0`. The heuristics flag the bare `except`, but the fix (`except Exception as e:`) still swallows the error and returns 0, so the real logic bug remains. The `e` variable is also unused.

**4. Misleading trace when the API fails (observed in Gemini mode).**
My first Gemini run used an invalid credential (Google returned `401 UNAUTHENTICATED`). `GeminiClient.complete()` catches *every* exception and returns `""`, so the agent never sees the real error. Its trace said *"LLM output was not parseable JSON. Falling back to heuristics"* and *"LLM returned empty output"*. Those messages blame the model's formatting for what was really an authentication failure. The `"API Error"` branch in `analyze()` and the UI warning that depends on it can never trigger. The results looked identical to heuristic mode, so without reading the trace carefully a user would think Gemini had run and agreed with the heuristics. The fallback kept the agent *safe* (risk decisions were unchanged), but it made the agent *dishonest about its own state*.

**5. False negative on a "weird" input.**
A file containing only a comment gets "low risk, auto-fix YES". That's harmless here, but it shows that "no issues found" is treated the same as "safe", even when there is nothing to analyze.

---

## 6) Heuristic vs Gemini comparison

**Run 1 (invalid credential, `mixed_issues.py`, `print_spam.py`, `cleanish.py`):** Every Gemini call failed with 401. Gemini mode produced *exactly* the same issues, fixes, scores and auto-fix decisions as heuristic mode, because both steps silently fell back to heuristics (see failure mode #4). Only the trace showed the difference ("Using LLM analyzer" → "Falling back to heuristics"). Lesson: matching outputs across modes doesn't prove the model agreed with you. It may mean the model never ran.

> **TODO: re-run `python run_gemini_compare.py` with a valid AI Studio key and complete the rest of this section.**

Questions to answer from that output:
- What did Gemini detect that heuristics did not? (Expectation: the division-by-zero masking in `mixed_issues.py`, the unclosed file in `flaky_try_except.py`.)
- What did heuristics catch consistently? (`print`, bare `except`, `TODO`. They are deterministic, so the results are identical on every run.)
- How did the proposed fixes differ? (Gemini rewrites the whole file, so it may also rename things or add `with open(...)`, which is more likely to trigger the new-calls and over-editing rules.)
- Did the risk scorer agree with my intuition?

---

## 7) Human-in-the-loop decision

**Scenario:** The fix changes *what the code does at runtime* rather than how it looks. This includes new function calls, changed return values, or changed exception handling (e.g. turning `except: return None` into code that raises).

- **Trigger:** The fix introduces calls that weren't in the original (implemented as Rule C), or the fix rewrites more than half the lines (Rule D).
- **Where:** In `risk_assessor.py`, because that's the single place that decides `should_autofix`. Both heuristic and Gemini fixes go through it, and it's easy to unit-test.
- **Message to the user:** *"This fix changes runtime behavior (new calls: logging.info). BugHound will not apply it automatically. Please review the diff before merging."*

---

## 8) Changes made and improvement idea

**Changes made during the Tinker (all covered by `tests/test_guardrails.py`; 13/13 tests pass, and the 4 new guardrail tests fail without the changes):**

1. **Part 2, analysis:** `analyze()` now normalizes severity casing and **falls back to heuristics** if the model returns any severity outside Low/Medium/High or an empty `msg`.
2. **Part 3, risk:** New risk signal: −25 when the fix introduces new function calls. This flipped `print_spam.py` from auto-fix YES → NO.
3. **Part 4, guardrail:** Over-editing check. If line similarity < 50%, then −30 and `should_autofix` is forced to False regardless of score.

**Proposed next improvement (low complexity):** Make "Heuristic only" mode truly offline by passing `client=None` instead of `MockClient()` in `bughound_app.py`. Also add an agent-level check in `propose_fix` that falls back to the heuristic fixer if an LLM rewrite drops function definitions that existed in the original (`def` names in the original ⊄ `def` names in the fix). This would turn failure mode #2 from "show a destructive fix and block it" into "never propose it". It can be tested with the same `ScriptedClient` pattern.

A second small fix, from failure mode #4: let `GeminiClient.complete()` re-raise API exceptions instead of returning `""`. The agent already has `try/except` blocks that log `"API Error: ..."` and fall back, so the trace and the UI warning would finally tell the truth about *why* it fell back.
