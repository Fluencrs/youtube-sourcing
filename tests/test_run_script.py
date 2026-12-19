"""run_brand.sh runs every phase on one date and stops on the first failing phase; phase1 keeps its replay recorder.
Offline: the phases are a stand-in that only records how it was called.

    python3 -m unittest discover -s tests -v
"""
import ast
import os
import shutil
import stat
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# stands in for .venv/bin/python: logs its arguments, and fails on the phase named in FAIL_PHASE
STUB = """#!/usr/bin/env bash
echo "$*" >> "$(dirname "$0")/../../calls.log"
[ -n "$FAIL_PHASE" ] && [ "$1" = "$FAIL_PHASE" ] && [[ "$*" != *--dry-run* ]] && { echo "boom" >&2; exit 3; }
exit 0
"""


class RunScript(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        shutil.copy(os.path.join(ROOT, "run_brand.sh"), self.d)
        os.makedirs(os.path.join(self.d, ".venv", "bin"))
        py = os.path.join(self.d, ".venv", "bin", "python")
        with open(py, "w") as f:
            f.write(STUB)
        os.chmod(py, os.stat(py).st_mode | stat.S_IEXEC)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def run_script(self, fail=""):
        env = dict(os.environ, FAIL_PHASE=fail, RUN_OWNER="tester")
        p = subprocess.run(["bash", os.path.join(self.d, "run_brand.sh"), "leafly", "--motion", "seeding"],
                           env=env, capture_output=True, text=True)
        with open(os.path.join(self.d, "calls.log")) as f:
            calls = [l.split() for l in f if l.strip()]
        return p, [c for c in calls if c[0].startswith("phase")]

    def test_every_phase_gets_the_same_date(self):
        p, calls = self.run_script()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual([c[0] for c in calls], ["phase1.py", "phase1.py", "phase2.py", "phase3.py"])
        dates = {c[c.index("--date") + 1] for c in calls}
        self.assertEqual(len(dates), 1, calls)

    def test_a_failing_phase_stops_the_run_with_an_error(self):
        for phase, later in (("phase1.py", "phase2.py"), ("phase2.py", "phase3.py")):
            p, calls = self.run_script(fail=phase)
            self.assertNotEqual(p.returncode, 0, "%s failed but the run reported success" % phase)
            self.assertNotIn(later, [c[0] for c in calls])


class ReplayRecorder(unittest.TestCase):
    def test_nothing_in_phase1_reuses_the_recorders_name(self):
        with open(os.path.join(ROOT, "phase1.py")) as f:
            main = next(n for n in ast.walk(ast.parse(f.read())) if isinstance(n, ast.FunctionDef) and n.name == "main")
        assigned = [t.id for n in ast.walk(main) if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)]
        rec = [t.id for n in ast.walk(main) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
               and getattr(n.value.func, "attr", "") == "Recorder" for t in n.targets if isinstance(t, ast.Name)]
        if not rec:
            self.skipTest("phase1 records no replay in this engine")
        self.assertEqual(assigned.count(rec[0]), 1, "phase1.main assigns %r more than once" % rec[0])


if __name__ == "__main__":
    unittest.main()
