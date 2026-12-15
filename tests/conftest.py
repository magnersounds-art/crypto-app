"""Shared pytest setup: keeps tests away from live data files."""
import importlib
import os
import sys
import tempfile
import warnings
from pathlib import Path

import pytest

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
# Any new code that writes a file must be added here.
_REDIRECTS = (
    ("home_history", "STORE", "data/home_history.json"),
    ("alt_volume", "STORE", "data/alt_volume_history.json"),
    ("fng_cache", "CACHE_PATH", "cache/fear_greed.json"),
    ("sentiment_sources", "_CACHE_DIR", "cache"),
    ("sentiment_sources", "_OI_CACHE", "cache/btc_oi.json"),
    ("sentiment_sources", "_TRENDS_CACHE", "cache/google_trends_btc.json"),
    ("exchange_intel_db", "DB_PATH", "data/exchange_intel.db"),
)

(_SANDBOX / "data").mkdir(exist_ok=True)
(_SANDBOX / "cache").mkdir(exist_ok=True)


def _loaded(mod_name):
    """The module under both import names, if loaded."""
    return [m for n in (mod_name, "logic." + mod_name) if (m := sys.modules.get(n)) is not None]


def _snap(p):
    try:
        s = p.stat()
        return (s.st_mtime_ns, s.st_size)
    except FileNotFoundError:
        return None


# Session-wide redirect: late background threads (history backfills) must never fall back to the real files.
_REAL = {}  # (module, attribute) -> the real path, recorded before redirecting
for _m, _a, _r in _REDIRECTS:
    _ok = False
    for _n in (_m, "logic." + _m):
        try:
            importlib.import_module(_n)
            _ok = True
        except Exception:
            pass
    if not _ok:
        warnings.warn(f"conftest: cannot import {_m}; its files are NOT protected")
        continue
    for _mod in _loaded(_m):
        if not hasattr(_mod, _a):  # loud on purpose: a renamed attribute would otherwise leak silently
            raise AttributeError(f"conftest: {_mod.__name__} has no {_a}; update _REDIRECTS")
        _REAL.setdefault((_m, _a), Path(getattr(_mod, _a)).resolve())
        setattr(_mod, _a, _SANDBOX / _r)

_BEFORE = {k: _snap(p) for k, p in _REAL.items()}


@pytest.fixture(autouse=True)
def _isolate_live_data(monkeypatch, tmp_path_factory):
    """Redirect every history / cache file the Home page writes to a per-test temp folder."""
    base = tmp_path_factory.mktemp("iso")
    (base / "cache").mkdir(exist_ok=True)
    (base / "data").mkdir(exist_ok=True)
    for mod_name, attr, rel in _REDIRECTS:
        for mod in _loaded(mod_name):
            monkeypatch.setattr(mod, attr, base / rel)  # raises if the attribute is gone
    yield


def pytest_sessionfinish(session, exitstatus):
    """Warn if a real data file changed during the run. If the app was open, the app may be the cause."""
    _EXIT["code"] = int(exitstatus)
    changed = [f"{m}.{a}: {p}" for (m, a), p in _REAL.items() if _snap(p) != _BEFORE[(m, a)]]
    if changed:
        print("\nWARNING: real data files changed during the test run:\n  " + "\n  ".join(changed))


_EXIT = {"code": 0}


def pytest_unconfigure(config):
    """Background history backfills (started by the Home page tests) can sit in rate-limit waits for
    minutes and hold the process open after the last test. Exit as soon as the summary is printed.
    Set PYTEST_NO_FORCE_EXIT=1 to turn this off."""
    import threading
    if os.environ.get("PYTEST_NO_FORCE_EXIT"):
        return
    stray = [t for t in threading.enumerate() if t is not threading.main_thread() and t.is_alive()]
    if stray:
        sys.stdout.flush()
        sys.stderr.write(f"conftest: exiting now, {len(stray)} background thread(s) still running\n")
        sys.stderr.flush()
        os._exit(_EXIT["code"])
