"""Provider exceptions and the ProviderSet bundle."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional


class ProviderError(Exception):
    """Any failure talking to an upstream data provider (message is safe to show to users)."""


class NotFound(ProviderError):
    pass


class RateLimited(ProviderError):
    def __init__(self, message: str = "rate limited", reset_at: Optional[datetime] = None):
        super().__init__(message)
        self.reset_at = reset_at


class BadCredentials(ProviderError):
    """The provider rejected our token (HTTP 401). Trying again cannot help."""


class ResponseTooLarge(ProviderError):
    pass


@dataclass
class ProviderSet:
    npm: Any
    pypi: Any
    github: Any
    osv: Any


def build_providers(settings, http) -> ProviderSet:
    from .github import GithubProvider
    from .npm import NpmProvider
    from .osv import OsvProvider
    from .pypi import PypiProvider

    return ProviderSet(
        npm=NpmProvider(http),
        pypi=PypiProvider(http),
        github=GithubProvider(http, token=settings.github_token),
        osv=OsvProvider(http),
    )
