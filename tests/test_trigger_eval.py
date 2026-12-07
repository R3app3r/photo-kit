"""Offline tests for .github/scripts/trigger_eval.py and evals/trigger_cases.json (no model calls)."""
import importlib.util
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("trigger_eval", os.path.join(ROOT, ".github", "scripts", "trigger_eval.py"))
te = importlib.util.module_from_spec(spec)
spec.loader.exec_module(te)


def stream(*events):
    return "\n".join(json.dumps(e) for e in events) + "\n"


def tool_use(name, skill=""):
    return {"type": "assistant", "message": {"content": [
        {"type": "text", "text": "Let me check."},
        {"type": "tool_use", "name": name, "input": {"skill": skill} if skill else {}}]}}


OK = {"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.001, "result": "done"}


class Parsing(unittest.TestCase):
    def test_skill_calls_and_matching(self):
        out = stream({"type": "system", "subtype": "init"}, tool_use("Skill", "my-skill:my-skill"), tool_use("Bash"), OK)
        names = te.skill_calls(out)
        self.assertEqual(names, ["my-skill:my-skill"])
        self.assertTrue(te.triggered(names, "my-skill"))
        self.assertTrue(te.triggered(["my-skill"], "my-skill"))
        self.assertFalse(te.triggered(["other:my-skill-two"], "my-skill"))
        self.assertEqual(te.skill_calls(stream(OK) + "not json\n"), [])

    def test_setup_errors_are_not_misses(self):
        login = {"type": "result", "subtype": "success", "is_error": True, "total_cost_usd": 0,
                 "result": "Not logged in. Please run /login"}
        with self.assertRaises(te.RunError):
            te.skill_calls(stream(login))
        with self.assertRaises(te.RunError):
            te.skill_calls(stream({"type": "result", "subtype": "error_during_execution", "is_error": False}))

    def test_missing_cli_exits_2(self):
        self.assertEqual(te.main(["--claude", os.path.join(ROOT, "no-such-claude")]), 2)


class Cases(unittest.TestCase):
    def test_cases_file(self):
        with open(os.path.join(ROOT, "evals", "trigger_cases.json"), encoding="utf-8") as fh:
            cases = json.load(fh)
        with open(os.path.join(ROOT, "SKILL.md"), encoding="utf-8") as fh:
            name = re.search(r"(?m)^name:\s*(\S+)", fh.read()).group(1)
        self.assertEqual(cases["skill"], name)
        self.assertGreaterEqual(len(cases["positive"]), 6)
        self.assertGreaterEqual(len(cases["negative"]), 4)
        prompts = [c["prompt"] for c in cases["positive"] + cases["negative"]]
        self.assertEqual(len(prompts), len(set(prompts)))
        self.assertTrue(all(c.get("owner") for c in cases["negative"]))


if __name__ == "__main__":
    unittest.main()
