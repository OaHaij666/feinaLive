import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src/feina"


class Boundaries(unittest.TestCase):
    def test_dependency_direction(self):
        features = {"live", "tools", "text", "embedding", "voice", "avatar", "playout"}
        allowed = {k: {"config"} for k in features}
        for consumer in ("text", "voice"):
            allowed[consumer].add("transport")
        allowed.update(
            transport=set(),
            kernel=set(),
            contracts={"kernel"},
            config=set(),
            agent={"kernel", "contracts"},
            activity={"contracts", "kernel"},
            cognition={"contracts", "kernel"},
            plugins=features
            | {"activity", "cognition", "agent", "kernel", "contracts", "config", "studio"},
            studio=features | {"config", "contracts", "activity", "cognition"},
            gateway=features | {"config", "studio", "contracts"},
            hosting={"contracts", "kernel", "plugins", "studio", "gateway"},
        )
        for path in ROOT.glob("*/**/*.py"):
            domain = path.relative_to(ROOT).parts[0]
            tree = ast.parse(path.read_text(encoding="utf8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [n.name for n in node.names]
                elif isinstance(node, ast.ImportFrom):
                    self.assertLessEqual(node.level, 1, path)
                    if node.level:
                        continue
                    names = (
                        [node.module]
                        if node.module != "feina"
                        else ["feina." + a.name for a in node.names]
                    )
                else:
                    continue
                for name in names:
                    if domain in {
                        "kernel",
                        "contracts",
                        "agent",
                        "activity",
                        "cognition",
                    } and not name.startswith("feina."):
                        self.assertIn(name.split(".")[0], sys.stdlib_module_names, path)
                    if domain in features | {"plugins"}:
                        self.assertNotIn(
                            name.split(".")[0], {"fastapi", "uvicorn", "langgraph"}, path
                        )
                    if name.startswith("feina."):
                        self.assertIn(name.split(".")[1], allowed[domain] | {domain}, path)

    def test_output_apps_are_separate(self):
        for role in ("overlay", "portrait", "shared"):
            for js in (ROOT.parents[1] / "web" / role).glob("*.js"):
                self.assertNotIn("/api/", js.read_text(encoding="utf8"))
