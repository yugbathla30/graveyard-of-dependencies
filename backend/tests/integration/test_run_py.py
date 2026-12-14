from __future__ import annotations

import importlib.util
from pathlib import Path


def test_run_py_reads_port(monkeypatch):
    calls = {}
    import uvicorn
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: calls.update(args=a, kwargs=k))
    monkeypatch.setenv("GRAVEYARD_PORT", "8123")
    spec = importlib.util.spec_from_file_location("run_py", Path(__file__).resolve().parents[2] / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.main()
    assert calls["args"] == ("app.main:app",) and calls["kwargs"] == {"host": "127.0.0.1", "port": 8123}
