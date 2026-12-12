import importlib
import os
import sys
import tempfile
from pathlib import Path

import pytest

# STALE: written for the old tile layout. Remove from this list once rewritten for the new Home page.
collect_ignore = ["test_home_titles.py", "test_home_sections.py"]

ROOT = Path(__file__).resolve().parents[1]

for path in (ROOT, ROOT / "logic"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

# ── Keep tests away from live data ───────────────────────────────────────────
# Tests run the real Home page with invented market data and headlines. Without isolation the page's normal
# history logging wrote those invented values into the real CSV / JSON history files. Everything below points the
# writers at a throw-away folder. Must be set before any app module is imported.
_SANDBOX = Path(tempfile.mkdtemp(prefix="crypto_app_tests_"))
os.environ["CRYPTO_APP_LOG_DIR"] = str(_SANDBOX / "logs")
os.environ["ARTICLE_INTEL_DB"] = str(_SANDBOX / "article_intel.db")
os.environ["CRYPTO_APP_MARKET_DB"] = str(_SANDBOX / "market_data.db")
(_SANDBOX / "logs").mkdir(parents=True, exist_ok=True)

# (module, attribute, path relative to the sandbox). Patched under both import names ("x" and "logic.x").
_REDIRECTS = (
    ("home_history", "STORE", "data/home_history.json"),
    ("alt_volume", "STORE", "data/alt_volume_history.json"),
    ("fng_cache", "CACHE_PATH", "cache/fear_greed.json"),
    ("sentiment_sources", "_CACHE_DIR", "cache"),
    ("sentiment_sources", "_OI_CACHE", "cache/btc_oi.json"),
    ("sentiment_sources", "_TRENDS_CACHE", "cache/google_trends_btc.json"),
)


# Session-wide redirect: late background threads (history backfills) must never fall back to the real files.
(_SANDBOX / "data").mkdir(exist_ok=True)
(_SANDBOX / "cache").mkdir(exist_ok=True)
for _m, _a, _r in _REDIRECTS:
    try:
        importlib.import_module(_m)
    except Exception:
        continue
    for _n in (_m, "logic." + _m):
        _mod = sys.modules.get(_n)
        if _mod is not None and hasattr(_mod, _a):
            setattr(_mod, _a, _SANDBOX / _r)


@pytest.fixture(autouse=True)
def _isolate_live_data(monkeypatch, tmp_path_factory):
    """Redirect every history / cache file the Home page writes to a per-test temp folder."""
    base = tmp_path_factory.mktemp("iso")
    (base / "cache").mkdir(exist_ok=True)
    for mod_name, _attr, _rel in _REDIRECTS:
        try:                                    # import first, so the page's own first import sees the patch
            importlib.import_module(mod_name)
        except Exception:
            pass
    for mod_name, attr, rel in _REDIRECTS:
        for name in (mod_name, "logic." + mod_name):
            mod = sys.modules.get(name)
            if mod is not None and hasattr(mod, attr):
                monkeypatch.setattr(mod, attr, base / rel)
    yield
