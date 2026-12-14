from __future__ import annotations

import json

import pytest

from app import cli
from app.domain import Vulnerability

from .fakes import FakeGithub, healthy_repo, npm_doc, standard_providers


@pytest.fixture
def fake(monkeypatch):
    prov = standard_providers()
    monkeypatch.setattr(cli, "provider_factory", lambda settings: prov)
    return prov


@pytest.fixture
def project_dir(tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    (d / "package.json").write_text('{"dependencies": {"lodash": "^4", "left-pad": "^1"}}')
    (d / "requirements.txt").write_text("requests==2.31.0\n")
    (d / "node_modules" / "junk").mkdir(parents=True)
    (d / "node_modules" / "junk" / "package.json").write_text('{"dependencies": {"evil": "1"}}')
    return d


def run(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_scan_directory_prints_table_exit_0(fake, project_dir, capsys):
    code, out, err = run(capsys, "scan", str(project_dir))
    assert code == 0, err
    assert "PACKAGE" in out and "DVI" in out and "lodash" in out and "requests" in out
    assert "evil" not in out and "one" not in out.split()  # node_modules skipped; transitive deps not listed
    assert "4.17.21" in out


def test_scan_single_manifest_file(fake, project_dir, capsys):
    code, out, _ = run(capsys, "scan", str(project_dir / "requirements.txt"))
    assert code == 0 and "requests" in out and "lodash" not in out


def test_json_output(fake, project_dir, capsys):
    code, out, err = run(capsys, "scan", str(project_dir), "--json")
    assert code == 0, err
    data = json.loads(out)  # stdout is pure JSON
    assert data["status"] == "completed" and data["passed"] is True and data["failing"] == []
    names = {d["name"] for d in data["dependencies"]}
    assert names == {"lodash", "left-pad", "requests"}
    d = next(x for x in data["dependencies"] if x["name"] == "lodash")
    assert d["dvi"] is not None and d["classification"] and d["resolved_version"] == "4.17.21"
    assert isinstance(data["overall_dvi"], int) and isinstance(data["warnings"], list)


def test_fail_under_exit_1(fake, project_dir, capsys):
    code, out, err = run(capsys, "scan", str(project_dir), "--fail-under", "100", "--json")
    data = json.loads(out)
    assert code == 1 and data["passed"] is False and data["failing"]
    assert "below 100" in data["failing"][0]["reasons"][0]
    code, _, err = run(capsys, "scan", str(project_dir), "--fail-under", "100")
    assert code == 1 and "FAIL" in err
    code, *_ = run(capsys, "scan", str(project_dir), "--fail-under", "0")
    assert code == 0


def test_deprecated_dependency_exit_1_even_without_threshold(fake, project_dir, capsys):
    fake.npm.docs["lodash"] = npm_doc("lodash", {"4.17.21": {}}, repo="lodash/lodash", deprecated="gone")
    code, out, _ = run(capsys, "scan", str(project_dir), "--json")
    data = json.loads(out)
    assert code == 1 and any("deprecated" in f["reasons"] for f in data["failing"])


def test_critical_vulnerability_exit_1(fake, project_dir, capsys):
    fake.osv.vulns[("npm", "lodash")] = [Vulnerability(id="GHSA-1", severity="critical")]
    code, out, _ = run(capsys, "scan", str(project_dir), "--json")
    assert code == 1 and "critical vulnerability" in json.loads(out)["failing"][0]["reasons"]
    fake.osv.vulns[("npm", "lodash")] = [Vulnerability(id="GHSA-1", severity="high")]
    code, *_ = run(capsys, "scan", str(project_dir))
    assert code == 0  # high (non critical) does not trip the gate


def test_missing_path_exit_2(fake, tmp_path, capsys):
    code, out, err = run(capsys, "scan", str(tmp_path / "nope"))
    assert code == 2 and "not found" in err and out == ""


def test_directory_without_manifests_exit_2(fake, tmp_path, capsys):
    (tmp_path / "x.txt").write_text("hi")
    code, _, err = run(capsys, "scan", str(tmp_path))
    assert code == 2 and "no supported manifests" in err


def test_unsupported_file_exit_2(fake, tmp_path, capsys):
    f = tmp_path / "package-lock.json"
    f.write_text("{}")
    code, _, err = run(capsys, "scan", str(f))
    assert code == 2 and "unsupported" in err


def test_usage_errors_exit_2(fake, capsys):
    assert run(capsys)[0] == 2
    assert run(capsys, "bogus")[0] == 2
    assert run(capsys, "scan")[0] == 2
    assert run(capsys, "scan", "x", "--fail-under", "abc")[0] == 2
    assert run(capsys, "scan", ".", "--fail-under", "101")[0] == 2
    assert run(capsys, "scan", ".", "--fail-under", "-1")[0] == 2


def test_help_exits_zero(capsys):
    assert cli.main(["--help"]) == 0


def test_invalid_github_url_exit_2(fake, capsys):
    code, _, err = run(capsys, "scan", "https://gitlab.com/o/r.git")  # not a github host: treated as path -> not found
    assert code == 2
    code, _, err = run(capsys, "scan", "https://github.com/onlyowner")
    assert code == 2 and "invalid" in err.lower()


def test_github_url_scan(monkeypatch, capsys):
    prov = standard_providers()
    prov.github = FakeGithub(trees={("o", "r"): ("main", ["package.json"])},
                             files={("o", "r", "package.json"): '{"dependencies": {"lodash": "^4"}}'})
    monkeypatch.setattr(cli, "provider_factory", lambda s: prov)
    code, out, err = run(capsys, "scan", "https://github.com/o/r", "--json")
    assert code == 0, err
    assert [d["name"] for d in json.loads(out)["dependencies"]] == ["lodash"]


def test_private_github_repo_scan_failure_exit_2(fake, capsys):
    code, out, err = run(capsys, "scan", "https://github.com/o/private")
    assert code == 2 and "private" in err.lower()


def test_partial_scan_still_exit_0_with_warnings(fake, project_dir, capsys):
    from app.services.providers.base import ProviderError
    fake.osv.fail = ProviderError("down")
    code, out, err = run(capsys, "scan", str(project_dir), "--json")
    data = json.loads(out)
    assert code == 0 and data["status"] == "partially_completed" and any("OSV" in w for w in data["warnings"])


def test_db_option_persists_cache(fake, project_dir, tmp_path, capsys):
    db = tmp_path / "keep" / "cache.db"
    assert run(capsys, "scan", str(project_dir), "--db", str(db))[0] == 0
    assert db.exists()
    calls = len(fake.npm.calls)
    assert run(capsys, "scan", str(project_dir), "--db", str(db))[0] == 0
    assert len(fake.npm.calls) == calls  # warm cache => no new registry calls


def test_default_db_is_temporary(fake, project_dir, capsys, tmp_path, monkeypatch):
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    assert run(capsys, "scan", str(project_dir))[0] == 0
    assert not list(tmp_path.glob("graveyard-cli-*"))


def test_module_is_runnable():
    import subprocess, sys
    r = subprocess.run([sys.executable, "-m", "app.cli", "--help"], capture_output=True, text=True, cwd=str(__import__("pathlib").Path(__file__).resolve().parents[2]))
    assert r.returncode == 0 and "scan" in r.stdout
