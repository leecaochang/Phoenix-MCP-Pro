"""Why a Pro write waits for a person whatever its capability allows, as Review shows it.

Each reason is catalog text: a str for agents and logs that also names the panel's translation. An
action or configuration key that sent a change here (such as shell_command) is a name and stays plain.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..approvals import DiffSource, _resolve_diff
from ..catalog_text import ReviewText, review_fields, review_text

TEMPLATE_REVIEW = review_text("reviewed.template")
PATTERN_REVIEW = review_text("reviewed.pattern")
QUERY_REVIEW = review_text("reviewed.query")
SECRET_REVIEW = review_text("reviewed.secretEntity")
HOST_CODE_REVIEW = review_text("reviewed.outsideCode")
HOME_ACTION_REVIEW = review_text("reviewed.homeAction")
COMPUTED_REVIEW = review_text("reviewed.computedOption")


def core_settings_reason(names: Iterable[str]) -> ReviewText:
    """The reason for a change to these core settings, named as configuration.yaml names them."""
    return review_text("reviewed.coreConfiguration", settings=sorted(names))


def sharing_reason(integrations: list[str]) -> ReviewText:
    """The reason for a change to integrations that share the home, named as configuration.yaml names them."""
    return review_text("reviewed.homeSharing", integrations=integrations)


def noting_reasons(diff: DiffSource, reasons: list[str]) -> DiffSource:
    """A diff that tells the reviewer why this change waits for them; unchanged when nothing sent it there."""
    if not reasons:
        return diff

    async def build() -> dict:
        return {**await _resolve_diff(diff), **review_fields(reviewed_actions=reasons)}
    return build
