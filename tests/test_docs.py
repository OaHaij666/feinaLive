"""Keep the published documentation navigable and the standalone example executable."""

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


class Documentation(unittest.TestCase):
    def test_relative_links_resolve(self):
        for path in [ROOT / "README.md", *DOCS.rglob("*.md")]:
            links = re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf8"))
            for link in links:
                if link.startswith(("http://", "https://", "#")):
                    continue
                with self.subTest(source=path.relative_to(ROOT), target=link):
                    target = (path.parent / link.split("#")[0]).resolve()
                    self.assertTrue(target.is_relative_to(ROOT) and target.exists(), target)

    def test_quickstart_works_without_site_packages(self):
        self.check_example("quickstart.md", repeats=2)

    def test_communication_example_works_without_site_packages(self):
        self.check_example("communication.md")

    def test_studio_example_uses_a_temporary_workspace(self):
        self.check_example("studio.md", installed=True)

    def test_streamer_actor_can_be_replaced_and_unloaded(self):
        self.check_example(DOCS / "architecture" / "streamer" / "implementation.md", installed=True)

    def check_example(self, name, repeats=1, installed=False):
        page = (DOCS / "plugin-development" / name).read_text(encoding="utf8")
        source = page.split("```python\n", 1)[1].split("```", 1)[0]
        expected = page.split("```text\n", 1)[1].split("```", 1)[0]
        run = subprocess.run(
            [sys.executable, "-X", "utf8", *([] if installed else ["-S"]), "-"],
            cwd=ROOT,
            input=source,
            encoding="utf8",
            env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout, expected * repeats)
