"""The campus services a user can sign in to; kept light for every CLI start."""

from enum import StrEnum


class ServiceChoice(StrEnum):
    MOODLE = "moodle"
    ARTEMIS = "artemis"
    ZULIP = "zulip"
    TUMONLINE = "tumonline"
    TUM_LIVE = "tum_live"

    @property
    def label(self) -> str:
        return {
            ServiceChoice.MOODLE: "Moodle",
            ServiceChoice.ARTEMIS: "Artemis",
            ServiceChoice.ZULIP: "Zulip",
            ServiceChoice.TUMONLINE: "TUMonline",
            ServiceChoice.TUM_LIVE: "TUM-Live",
        }[self]


def available_services() -> tuple[ServiceChoice, ...]:
    from tum_mcp.extensions import lecture_enabled

    return tuple(
        service
        for service in ServiceChoice
        if service != ServiceChoice.TUM_LIVE or lecture_enabled()
    )
