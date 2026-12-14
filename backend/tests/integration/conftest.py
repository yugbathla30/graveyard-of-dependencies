from __future__ import annotations

import pytest

from app.core.config import Settings
from app.db.session import init_db, make_engine, make_session_factory

from .fakes import FakeGithub, FakeOsv, make_providers, standard_providers  # noqa: F401


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        github_token="ghp_secret_token_value",
        api_token=None,
        static_dir=None,
        rate_limit_per_min=1000,
        osv_enabled=True,
    )


@pytest.fixture
def engine(settings):
    eng = make_engine(settings.database_url)
    init_db(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def session_factory(engine):
    return make_session_factory(engine)


@pytest.fixture
def providers():
    return standard_providers()


# ---------------------------------------------------------------- pipeline helpers
import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import select  # noqa: E402

from app.db.models import Project, Scan  # noqa: E402
from app.db.session import session_scope  # noqa: E402
from app.workers.assess import PipelineContext  # noqa: E402

from .fakes import NOW, PACKAGE_JSON, REQUIREMENTS  # noqa: E402,F401


class Clock:
    def __init__(self, now: datetime = NOW):
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now = self.now + timedelta(**kw)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def ctx(settings, session_factory, providers, clock) -> PipelineContext:
    settings.cache_ttl_hours = 24
    return PipelineContext(settings=settings, session_factory=session_factory, providers=providers, clock=clock)


def new_scan(factory, *, files=None, repo=None, name="demo", project_id=None, clock=None) -> int:
    """Create a queued scan. ``files`` = {path: content} for uploads, ``repo`` = 'owner/name' for github."""
    with session_scope(factory) as s:
        if project_id is None:
            if repo:
                p = Project(name=name, source_type="github", source_ref=f"https://github.com/{repo}".lower())
            else:
                p = Project(name=name, source_type="upload", source_ref=f"upload:{name}-{len(s.scalars(select(Project.id)).all())}")
            s.add(p)
            s.flush()
            project_id = p.id
        proj = s.get(Project, project_id)
        data = None
        if proj.source_type == "upload":
            if files is None:  # rescan: reuse the project's stored input
                prev = s.scalar(select(Scan).where(Scan.project_id == project_id, Scan.input.is_not(None)).order_by(Scan.id.desc()))
                data = prev.input if prev else None
            else:
                data = {"files": [{"path": k, "content": v} for k, v in files.items()]}
        sc = Scan(project_id=project_id, status="queued", input=data, created_at=clock() if clock else NOW)
        s.add(sc)
        s.flush()
        return sc.id


@pytest.fixture
def make_scan(session_factory, clock):
    def make(**kw) -> int:
        return new_scan(session_factory, clock=clock, **kw)
    return make
