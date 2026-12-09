"""A stand-in for Slack in tests: records what the bot posts, serves reactions."""

from dataclasses import dataclass, field

MESSAGE = "1765190000.000100"
"""Slack's id of a message showing an order (see Order.message_ts)."""


@dataclass(frozen=True)
class Post:
    channel: str
    text: str
    thread_ts: str | None
    ts: str


@dataclass
class FakeSlack:
    """Remembers every post and gives it a new ts, like Slack would."""

    posts: list[Post] = field(default_factory=list)
    failures: int = 0  # how many posts fail before posting works
    # Reactions per message ts, as Slack.reactions returns them; a ts listed
    # in `unreadable` raises instead (a deleted message).
    reactions_on: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    unreadable: set[str] = field(default_factory=set)

    @staticmethod
    def ts(number: int) -> str:
        """The ts this fake gives its n-th post (counting from 1)."""
        return f"1765190000.{number:06d}"

    def post(self, channel: str, text: str, thread_ts: str | None = None) -> str:
        if self.failures:
            self.failures -= 1
            raise ConnectionError("Slack is down")
        ts = self.ts(len(self.posts) + 1)
        self.posts.append(Post(channel, text, thread_ts, ts))
        return ts

    def reactions(self, channel: str, ts: str) -> dict[str, list[str]]:
        if ts in self.unreadable:
            raise LookupError("message_not_found")
        return self.reactions_on.get(ts, {})
