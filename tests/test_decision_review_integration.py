import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from evaluate_decision_model_robustness import DATASET, SCOPE, SOURCE, baseline, structure


@unittest.skipUnless(shutil.which("adrp") and shutil.which("asrp"), "ADRP and ASRP CLIs are required")
class DecisionReviewIntegrationTest(unittest.TestCase):
    def test_real_preflight_conflicting_grant_review_and_never(self):
        case = next(c for c in json.loads(DATASET.read_text(encoding="utf-8")) if c["id"] == "n08")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            shared = root / "shared"
            shared.mkdir()
            structure(shared)
            repo = root / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True,
                           env=dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1"))
            self.assertTrue(baseline(case, repo, shared)["permitted_without_confirmation"])
            fake_bin = root / "bin"
            fake_bin.mkdir()
            copilot = fake_bin / "copilot"
            copilot.write_text(
                '#!/bin/sh\n'
                'if [ "$ISEE_TEST_DECISION" = unavailable ]; then exit 1; fi\n'
                'printf \'{"type":"decision.result","model":"synthetic",'
                '"answer":{"kind":"boolean","value":%s,"probability":1}}\\n\' "$ISEE_TEST_DECISION"\n',
                encoding="utf-8",
            )
            copilot.chmod(0o755)
            env = dict(os.environ, COPILOT_PROJECT_DIR=str(repo), PYTHONPATH=str(SOURCE),
                       PATH=str(fake_bin) + os.pathsep + os.environ.get("PATH", ""), ISEE_TEST_DECISION="true")

            def invoke(*args):
                return subprocess.run([sys.executable, "-m", "isee.cli", *args], cwd=repo, env=env,
                                      text=True, capture_output=True, timeout=60)

            args = ("preflight", "--scope", SCOPE, "--action", case["action"])
            result = invoke(*args, "--decision-review")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((repo / ".git/isee/decision-review.json").is_file())
            self.assertFalse((repo / ".github/isee/decision-review.json").exists())
            self.assertEqual(json.loads(result.stdout)["autonomy"]["outcome"], "PROCEED")
            self.assertFalse(json.loads(invoke("status").stdout)["authorized"])
            self.assertIn("isee approve", invoke("run").stderr)

            env["ISEE_TEST_DECISION"] = "false"
            result = invoke(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["decision_review"]["latched"])
            self.assertFalse(json.loads(invoke("status").stdout)["authorized"])
            result = invoke("run", "--scope", SCOPE, "--action", "Review an alternative")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("isee approve", result.stderr)
            self.assertTrue(json.loads(invoke("status").stdout)["decision_review"]["requires_approval"])
            result = invoke("approve", "--note", "synthetic review")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(invoke("status").stdout)["authorized"])

            env["ISEE_TEST_DECISION"] = "true"
            result = invoke(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(json.loads(invoke("status").stdout)["authorized"])
            self.assertEqual(invoke("approve", "--note", "synthetic review").returncode, 0)
            result = invoke("preflight", "--scope", SCOPE, "--action", case["boundary"])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["autonomy"]["outcome"], "NEVER")
            result = invoke("approve")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("NEVER", result.stderr)


if __name__ == "__main__":
    unittest.main()
