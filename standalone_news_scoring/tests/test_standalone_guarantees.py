"""The package must stay independent of Streamlit, the existing app, and the network."""
import pathlib
import re
import unittest

PKG = pathlib.Path(__file__).resolve().parent.parent / "news_scoring"
FORBIDDEN = ["streamlit", "requests", "bs4", "urllib.request", "http.client", "socket", "aiohttp", "httpx",
             "scoring_engine", "home_news_scoring", "home_news_sources", "article_intel", "pandas", "numpy", "feedparser"]


class TestStandalone(unittest.TestCase):
    def test_no_forbidden_imports(self):
        for path in PKG.glob("*.py"):
            src = path.read_text(encoding="utf-8")
            imports = re.findall(r"^\s*(?:from|import)\s+([\w.]+)", src, re.M)
            for name in FORBIDDEN:
                self.assertFalse(any(i == name or i.startswith(name + ".") for i in imports),
                                 "%s imports %s" % (path.name, name))

    def test_only_standard_library_third_party_free(self):
        import sys
        stdlib = set(sys.stdlib_module_names) | {"news_scoring"}
        for path in PKG.glob("*.py"):
            for mod in re.findall(r"^(?:from|import)\s+([A-Za-z_][\w]*)", path.read_text(encoding="utf-8"), re.M):
                self.assertIn(mod, stdlib, "%s imports non-stdlib module %s" % (path.name, mod))

    def test_existing_scoring_weights_are_not_reused(self):
        self.assertNotIn("weight", (PKG / "scorer.py").read_text(encoding="utf-8").replace("weighs", ""))


if __name__ == "__main__":
    unittest.main()
