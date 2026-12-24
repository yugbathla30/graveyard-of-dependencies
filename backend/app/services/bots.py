"""Recognise automation accounts, so dependency bots are not mistaken for maintainers."""
from __future__ import annotations

import re

# "dependabot[bot]", "semantic-release-bot", "Renovate Bot", "k8s-ci-robot"; never "talbot" or "abbot".
_BOT_SUFFIX = re.compile(r"(?:\[bot\]|(?:^|[-_. ])(?:ro)?bot)$", re.IGNORECASE)
_KNOWN = frozenset(
    {
        "allcontributors", "copilot-swe-agent", "dependabot", "dependabot-preview", "github action",
        "github actions", "github-actions", "greenkeeper", "imgbot", "mergify", "pre-commit-ci", "renovate",
        "semantic-release", "travis ci", "weblate",
    }
)


def is_bot(name: str) -> bool:
    n = (name or "").strip()
    return bool(n) and (n.lower() in _KNOWN or bool(_BOT_SUFFIX.search(n)))
