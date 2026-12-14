from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.db import models as m
from app.db.session import init_db, make_engine, make_session_factory, session_scope

EXPECTED_TABLES = {
    "projects", "packages", "health_snapshots", "vulnerabilities", "scans", "project_dependencies",
    "dependency_edges", "notifications", "alternative_cache",
}


def test_migrations_create_all_tables(engine):
    names = set(inspect(engine).get_table_names())
    assert EXPECTED_TABLES <= names
    assert "alembic_version" in names


def test_init_db_is_idempotent(engine):
    init_db(engine)
    init_db(engine)


def test_migration_matches_models(engine):
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": False}), m.Base.metadata)
    assert diff == []


def test_sqlite_pragmas(engine):
    with engine.connect() as c:
        assert c.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert c.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert c.execute(text("PRAGMA busy_timeout")).scalar() == 5000
        assert c.execute(text("PRAGMA synchronous")).scalar() == 1  # NORMAL


def test_make_engine_creates_parent_dir(tmp_path):
    eng = make_engine(f"sqlite:///{tmp_path / 'a' / 'b' / 'x.db'}")
    init_db(eng)
    assert (tmp_path / "a" / "b" / "x.db").exists()
    eng.dispose()


def test_in_memory_engine_works():
    eng = make_engine("sqlite://")
    init_db(eng)
    with session_scope(make_session_factory(eng)) as s:
        s.add(m.Project(name="p", source_type="upload", source_ref="upload:1"))
    with session_scope(make_session_factory(eng)) as s:
        assert s.scalar(select(func.count()).select_from(m.Project)) == 1


def test_datetimes_roundtrip_tz_aware(session_factory):
    when = datetime(2025, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    with session_scope(session_factory) as s:
        s.add(m.Project(name="p", source_type="github", source_ref="https://github.com/o/r", created_at=when))
    with session_scope(session_factory) as s:
        got = s.scalars(select(m.Project)).one().created_at
    assert got == when and got.tzinfo is not None


def test_project_defaults(session_factory):
    with session_scope(session_factory) as s:
        p = m.Project(name="p", source_type="github", source_ref="r")
        s.add(p)
        s.flush()
        assert p.monitor_enabled is False and p.monitor_interval_hours == 24 and p.created_at.tzinfo


def test_unique_project_source(session_factory):
    with session_scope(session_factory) as s:
        s.add(m.Project(name="a", source_type="github", source_ref="https://github.com/o/r"))
    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as s:
            s.add(m.Project(name="b", source_type="github", source_ref="https://github.com/o/r"))


def test_unique_package_identity(session_factory):
    with session_scope(session_factory) as s:
        s.add(m.Package(ecosystem="npm", normalized_name="a", display_name="a"))
        s.add(m.Package(ecosystem="pypi", normalized_name="a", display_name="a"))  # different ecosystem ok
    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as s:
            s.add(m.Package(ecosystem="npm", normalized_name="a", display_name="A"))


def test_unique_osv_id_and_alt_cache(session_factory):
    with session_scope(session_factory) as s:
        pkg = m.Package(ecosystem="npm", normalized_name="a", display_name="a")
        s.add(pkg)
        s.add(m.Vulnerability(osv_id="GHSA-1", data={"a": 1}))
        s.flush()
        s.add(m.AlternativeCache(package_id=pkg.id, items=[]))
    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as s:
            s.add(m.Vulnerability(osv_id="GHSA-1", data={}))
    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as s:
            pid = s.scalars(select(m.Package.id)).first()
            s.add(m.AlternativeCache(package_id=pid, items=[]))


def test_foreign_keys_enforced(session_factory):
    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as s:
            s.add(m.Scan(project_id=999, status="queued"))


def _seed(factory):
    with session_scope(factory) as s:
        proj = m.Project(name="p", source_type="github", source_ref="r")
        other = m.Project(name="o", source_type="github", source_ref="o")
        pkg = m.Package(ecosystem="npm", normalized_name="a", display_name="a")
        s.add_all([proj, other, pkg])
        s.flush()
        scan = m.Scan(project_id=proj.id, status="completed", warnings=["w"], manifests=[], input={"files": []})
        s.add(scan)
        s.flush()
        s.add(m.ProjectDependency(scan_id=scan.id, project_id=proj.id, package_id=pkg.id, name="a", ecosystem="npm",
                                  source_files=["package.json"]))
        s.add(m.ProjectDependency(scan_id=scan.id, project_id=proj.id, package_id=None, name="g", ecosystem="npm",
                                  skipped_reason="git"))
        s.add(m.DependencyEdge(scan_id=scan.id, parent_package_id=None, child_package_id=pkg.id))
        s.add(m.Notification(project_id=proj.id, package_id=pkg.id, kind="deprecated", message="x"))
        s.add(m.Notification(project_id=other.id, package_id=None, kind="deprecated", message="y"))
        s.add(m.HealthSnapshot(package_id=pkg.id, dvi=50, classification="at_risk", confidence=80,
                               deterioration_level="none", components=[], model_version="dvi-1.0"))
        return proj.id


def _count(factory, model):
    with session_scope(factory) as s:
        return s.scalar(select(func.count()).select_from(model))


def test_project_delete_cascades_but_keeps_packages(session_factory):
    pid = _seed(session_factory)
    with session_scope(session_factory) as s:
        s.delete(s.get(m.Project, pid))
    assert _count(session_factory, m.Scan) == 0
    assert _count(session_factory, m.ProjectDependency) == 0
    assert _count(session_factory, m.DependencyEdge) == 0
    assert _count(session_factory, m.Notification) == 1  # the other project's one stays
    assert _count(session_factory, m.Package) == 1
    assert _count(session_factory, m.HealthSnapshot) == 1


def test_package_delete_cascades_snapshots_and_edges(session_factory):
    _seed(session_factory)
    with session_scope(session_factory) as s:
        s.delete(s.scalars(select(m.Package)).one())
    assert _count(session_factory, m.HealthSnapshot) == 0
    assert _count(session_factory, m.DependencyEdge) == 0
    with session_scope(session_factory) as s:  # dependency rows survive with package_id NULL
        assert s.scalars(select(m.ProjectDependency.package_id)).all() == [None, None]


def test_json_columns_roundtrip(session_factory):
    with session_scope(session_factory) as s:
        s.add(m.Package(ecosystem="npm", normalized_name="a", display_name="a", signals={"k": [1, 2, {"z": None}]}))
    with session_scope(session_factory) as s:
        assert s.scalars(select(m.Package)).one().signals == {"k": [1, 2, {"z": None}]}
