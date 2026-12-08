"""A stand-in for Slack in tests: records what the bot posts."""

from dataclasses import dataclass, field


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

    def post(self, channel: str, text: str, thread_ts: str | None = None) -> str:
        if self.failures:
            self.failures -= 1
            raise ConnectionError("Slack is down")
        ts = f"1765190000.{len(self.posts) + 1:06d}"
        self.posts.append(Post(channel, text, thread_ts, ts))
        return ts
