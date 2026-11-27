"""Who may read what. A document may list the groups that can read it (`access` in its front matter);
a document with no list is open to everyone.

The asking user's groups come from a header set by a single-sign-on proxy in front of the server,
such as oauth2-proxy's X-Forwarded-Groups (several groups joined by commas). The header's name is a
setting and is off by default: with no header configured nothing in a request is trusted, and every
request sees only the documents open to everyone. The header must only be trusted when the server
can be reached through that proxy alone, because anyone who can reach the server directly can send
any header they like.

Restricted passages are filtered inside both searches, so they are never ranked, re-ranked or sent
to a model for a user who cannot read them; the pages and the JSON API apply the same rule.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Viewer:
    groups: frozenset[str] = frozenset()
    user: str | None = None

    def can_see_access(self, access: tuple[str, ...] | None) -> bool:
        """Groups are matched exactly. An empty list means no one."""
        return access is None or bool(self.groups & set(access))

    def can_see(self, meta) -> bool:
        return self.can_see_access(meta.access)


EVERYONE = Viewer()  # no groups: sees only the documents open to everyone


def parse_groups(values: list[str]) -> frozenset[str]:
    return frozenset(g.strip() for v in values for g in v.split(",") if g.strip())


def viewer_from_headers(headers: Mapping[str, str], groups_header: str, user_header: str = "") -> Viewer:
    """The asking user, from the trusted headers. Header names are case-insensitive; an unset header name trusts nothing."""
    if not groups_header:
        return EVERYONE
    lower = {k.lower(): v for k, v in headers.items()}
    getlist = getattr(headers, "getlist", None)
    raw = getlist(groups_header) if getlist else ([lower[groups_header.lower()]] if groups_header.lower() in lower else [])
    user = lower.get(user_header.lower()) if user_header else None
    return Viewer(parse_groups(list(raw)), (user or "").strip() or None)
