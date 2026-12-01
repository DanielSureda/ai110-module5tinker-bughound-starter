"""
Compare Heuristic vs Gemini mode on a few sample files.

Each Gemini run uses up to 2 API requests (analyze + fix), so the default
set of 3 files costs at most 6 of your ~20 free-tier requests.

Usage:
    python run_gemini_compare.py                       # default 3 files
    python run_gemini_compare.py sample_code/cleanish.py
"""
import os
import sys

from dotenv import load_dotenv

from bughound_agent import BugHoundAgent
from llm_client import GeminiClient

DEFAULT_FILES = [
    "sample_code/mixed_issues.py",
    "sample_code/print_spam.py",
    "sample_code/cleanish.py",
]


def show(label, result):
    risk = result["risk"]
    print(f"--- {label}")
    for i in result["issues"]:
        print(f"  issue: [{i['severity']}] {i['type']}: {i['msg']}")
    print(f"  risk: {risk['level']} score={risk['score']} autofix={risk['should_autofix']}")
    for r in risk["reasons"]:
        print(f"    - {r}")
    print("  fixed code:")
    print("    " + result["fixed_code"].replace("\n", "\n    "))
    print("  trace:")
    for e in result["logs"]:
        print(f"    {e['step']}: {e['message']}")


def main():
    load_dotenv()
    files = sys.argv[1:] or DEFAULT_FILES
    # "gemini-flash-lite-latest" and "gemini-2.5-flash" returned 404 for a new key.
    gemini = GeminiClient(model_name=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"))
    for path in files:
        with open(path, encoding="utf-8") as f:
            code = f.read()
        print("=" * 70)
        print(path)
        show("HEURISTIC", BugHoundAgent(client=None).run(code))
        show("GEMINI", BugHoundAgent(client=gemini).run(code))


if __name__ == "__main__":
    main()
