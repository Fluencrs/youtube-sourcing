"""Repo rules every sourcing engine keeps: the skill within the Agent Skills limits, keys and creator data
out of git, scripts executable, every Python file compiling, house style in the docs. Offline.
(Shared by the sourcing engines; synced from creator-sourcing-core.)

    python3 -m unittest discover -s tests -v
"""
import glob
import os
import py_compile
import re
import subprocess
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILLS = glob.glob(os.path.join(ROOT, ".claude", "skills", "*", "SKILL.md"))
SPEC_SKILL_LINES = 500          # Agent Skills spec: keep SKILL.md under 500 lines
SPEC_DESCRIPTION_CHARS = 1024   # Agent Skills spec: description max length


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class Skill(unittest.TestCase):
    def test_one_skill_with_valid_frontmatter(self):
        self.assertEqual(len(SKILLS), 1, "one skill per engine")
        text = read(SKILLS[0])
        m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
        self.assertTrue(m, "SKILL.md needs YAML frontmatter")
        fm = yaml.safe_load(m.group(1))
        self.assertEqual(fm.get("name"), os.path.basename(os.path.dirname(SKILLS[0])), "the name matches the skill folder")
        self.assertTrue(fm.get("description"))
        self.assertLessEqual(len(fm["description"]), SPEC_DESCRIPTION_CHARS)
        self.assertLess(text.count("\n"), SPEC_SKILL_LINES, "SKILL.md is too long: move detail into references/")

    def test_files_the_skill_points_to_exist(self):
        text, skill_dir = read(SKILLS[0]), os.path.dirname(SKILLS[0])
        for ref in sorted(set(re.findall(r"references/[\w.-]+\.md", text))):
            self.assertTrue(os.path.exists(os.path.join(skill_dir, ref)), "missing %s" % ref)
        for ref in sorted(set(re.findall(r"motions/(\w+)\.md", text))):
            self.assertTrue(os.path.exists(os.path.join(ROOT, "motions", ref + ".md")), "missing motions/%s.md" % ref)


class Safety(unittest.TestCase):
    def test_keys_and_creator_data_stay_out_of_git(self):
        if subprocess.run(["git", "rev-parse"], cwd=ROOT, capture_output=True).returncode:
            self.skipTest("not a git checkout")
        # files inside each folder: git cannot tell that a path which does not exist (as on CI) is a folder
        paths = [".env", ".leak-patterns.local", "config/acme.yml", "crm/acme/contacts.csv", "out/acme/2026-01-01/results.json",
                 "state/acme.db", "stage5/acme/build_2026-01-01.py", ".venv/bin/python"]
        out = subprocess.run(["git", "check-ignore", "--no-index"] + paths, cwd=ROOT, capture_output=True, text=True).stdout.split()
        self.assertEqual(sorted(out), sorted(paths), "not ignored: %s" % sorted(set(paths) - set(out)))
        tracked = subprocess.run(["git", "check-ignore", "--no-index", "config/_template.yml", "stage5/_template_build.py", "motions/trusted.yml"],
                                 cwd=ROOT, capture_output=True, text=True).stdout.split()
        self.assertEqual(tracked, [], "templates and motion files must stay tracked")

    def test_env_example_carries_no_values(self):
        p = os.path.join(ROOT, ".env.example")
        if not os.path.exists(p):
            self.skipTest("no .env.example")
        lines = [l for l in read(p).splitlines() if l.strip() and not l.startswith("#")]
        self.assertTrue(lines)
        self.assertTrue(all(l.rstrip().endswith("=") for l in lines), ".env.example must not carry values")

    def test_scripts_are_executable(self):
        for f in ("run_brand.sh", "scripts/leak-scan.sh"):
            self.assertTrue(os.access(os.path.join(ROOT, f), os.X_OK), "%s is not executable" % f)


class Code(unittest.TestCase):
    def test_python_compiles(self):
        for p in glob.glob(os.path.join(ROOT, "**", "*.py"), recursive=True):
            rel = os.path.relpath(p, ROOT)
            if rel.startswith(".venv") or (rel.startswith("stage5" + os.sep) and rel != os.path.join("stage5", "_template_build.py")):
                continue  # the environment, and per-brand builders (git-ignored data)
            py_compile.compile(p, doraise=True)


class Docs(unittest.TestCase):
    def test_house_style(self):
        docs = [os.path.join(ROOT, f) for f in ("CLAUDE.md", "README.md") if os.path.exists(os.path.join(ROOT, f))]
        docs += SKILLS + glob.glob(os.path.join(ROOT, "motions", "*.md"))
        for p in docs:
            self.assertNotIn("—", read(p), "%s: use a spaced hyphen, not an em dash" % os.path.relpath(p, ROOT))


if __name__ == "__main__":
    unittest.main()
