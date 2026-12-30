"""Identity and delivery settings for the Technology Brief workflows."""

from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True)
class Edition:
    workflow: str
    prefix: str
    title: str
    lookback: timedelta

    def storage_path(self, day):
        return f"cadence-briefs/{self.prefix}/{day.isoformat()}.md"

    def request_id(self, day):
        return f"{self.prefix}-{day.isoformat()}"


DAILY = Edition("daily-tech-brief", "daily", "Technology Brief", timedelta(days=2))
WEEKLY = Edition("weekly-engineering-reads", "weekly", "Weekly Engineering Reads", timedelta(days=7))


def edition_for(workflow):
    # Existing CLI exports may use custom daily workflow IDs.
    return WEEKLY if workflow == WEEKLY.workflow else DAILY


def story_target(data, available):
    """Bound scheduled and weekly selections by the configured count and the pool."""
    shared = data.get("shared", {})
    if not isinstance(shared, dict):
        raise ValueError("Invalid shared settings")
    requested = data["workflow"].get("count", shared.get("count", 5))
    if type(requested) is not int or requested < 1:
        raise ValueError("Invalid story count")
    return min(requested, 5, available)
