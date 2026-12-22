"""The upstream GrowBot policy watch (jbrain.growbot.upstream) and its routes.

GitHub is two fakes: the commits Atom feed in GitHub's own shape, and a compare answer built
from the real upstream history (britcruise9/GrowBot 57d5322 → 4a2cfc2, trimmed).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from jbrain.api import growbot_upstream
from jbrain.api.deps import current_debug_principal, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.growbot import upstream, upstream_site
from jbrain.growbot.upstream import Pin, UpstreamWatch, is_policy_path, read_pin
from jbrain.growbot.upstream_site import SitePin, SiteUnreadable, read_site_pin, site_changes
from jbrain.main import _growbot_site_fetch
from jbrain.web.fetch import FetchedFile, WebFetcher, WebFetchError

PIN = "4a2cfc29ea5e79a2f1d5e9df30a602729d67b71b"
OLD = "57d5322dd4c9729604728df2083b5d9d81972feb"
NEW = "9e41b07c22d1a0e5b0c3d4f5a6b7c8d9e0f1a2b3"
OWNER = PrincipalInfo(id="00000000-0000-0000-0000-000000000001", kind="owner", label="owner")
DEBUG = PrincipalInfo(id="cap1", kind="capability_token", label="token")


def feed(*commits: tuple[str, str]) -> bytes:
    entries = "".join(
        f"""<entry>
  <id>tag:github.com,2008:Grit::Commit/{sha}</id>
  <link type="text/html" rel="alternate" href="https://github.com/britcruise9/GrowBot/commit/{sha}"/>
  <title>{title}</title>
  <updated>2026-11-09T10:00:00Z</updated>
  <author><name>britcruise9</name></author>
</entry>"""
        for sha, title in commits
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="en-US">
  <id>tag:github.com,2008:/britcruise9/GrowBot/commits/main</id>
  <link type="text/html" rel="alternate" href="https://github.com/britcruise9/GrowBot/commits/main"/>
  <title>Recent Commits to GrowBot:main</title>
  <updated>2026-11-09T10:00:00Z</updated>
  {entries}
</feed>""".encode()


def compare(files: list[Any], ahead: int = 2) -> bytes:
    return json.dumps(
        {
            "status": "ahead",
            "ahead_by": ahead,
            "commits": [
                {
                    "sha": "a" * 40,
                    "commit": {
                        "message": "policies: diy-v2 walk\n\nlong body",
                        "committer": {"date": "2026-11-01T00:00:00Z"},
                    },
                },
                {
                    "sha": NEW,
                    "commit": {
                        "message": "normal-spin: retune cw",
                        "committer": {"date": "2026-11-09T00:00:00Z"},
                    },
                },
                "junk",
            ],
            "files": files,
        }
    ).encode()


FILES: list[Any] = [
    {"filename": "app/policies/diy-v2/walk_fwd.json", "status": "added"},
    {"filename": "app/policies/normal-spin-1005/cw.json", "status": "modified"},
    {"filename": "app/policy_drrma.json", "status": "removed"},
    {
        "filename": "policy/forward/forward_90mm.json",
        "previous_filename": "policy/forward/forward_85mm.json",
        "status": "renamed",
    },
    {"filename": "policy/Harsh_policies/X/step_1.pkl", "status": "added"},
    {"filename": "app/v3/next.html", "status": "modified"},
    {"filename": "README.md", "status": "modified"},
    {"no": "filename"},
    "junk",
]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# growbot.dev as the box was built from it: the page, a module it loads, a GitHub-only file it
# serves unchanged, and a live-pinned one.
SITE: dict[str, bytes] = {
    "v3/next.html": b'<script src="/v3/stage.js?v=1"></script><script src="/v3/mespeak.js">'
    b'</script><script>import("https://cdn.example/x.js")</script>',
    "v3/stage.js": b"import a from './dep.mjs';",
    "v3/dep.mjs": b"dep",
    "parts.js": b"parts",
}


def site_pin(**over: bytes) -> SitePin:
    built = {rel: _sha(data) for rel, data in SITE.items()}
    # A GitHub file the site does not serve (the repo's own README) is not news.
    built["policies/x.json"] = _sha(b"{}")
    built.update({k: _sha(v) for k, v in over.items()})
    return SitePin(built, frozenset({"v3/next.html", "v3/stage.js"}), frozenset({"v3/mespeak.js"}))


class Box:
    """The watch's world: a clock, a settings row, the notifications, and what GitHub says."""

    def __init__(self, pin: str | None = PIN) -> None:
        self.now = datetime(2026, 11, 12, tzinfo=UTC)
        self.stored: object = None
        self.notes: list[tuple[str, str]] = []
        self.heard = True
        self.feed: bytes | Exception = feed((PIN, "app: live copy"))
        self.compare: bytes | Exception = compare(FILES)
        self.asked: list[str] = []
        self.pin = Pin("britcruise9", "GrowBot", pin) if pin else None
        # growbot.dev: a path's bytes (absent: a 404), or an error for the whole site.
        self.site: dict[str, bytes] = dict(SITE)
        self.site_down: Exception | None = None
        self.site_pin: SitePin | None = site_pin()
        self.site_asked: list[str] = []

    async def fetch_feed(self, url: str) -> bytes:
        self.asked.append(url)
        if isinstance(self.feed, Exception):
            raise self.feed
        return self.feed

    async def fetch_json(self, url: str) -> bytes:
        self.asked.append(url)
        if isinstance(self.compare, Exception):
            raise self.compare
        return self.compare

    async def load(self) -> object:
        return self.stored

    async def save(self, record: dict[str, object]) -> None:
        self.stored = json.loads(json.dumps(record))

    def notify(self, title: str, body: str) -> bool:
        self.notes.append((title, body))
        return self.heard

    def watch(self) -> UpstreamWatch:
        return UpstreamWatch(
            pin=lambda: self.pin,
            fetch_feed=self.fetch_feed,
            fetch_json=self.fetch_json,
            load=self.load,
            save=self.save,
            notify=self.notify,
            now=lambda: self.now,
            site_pin=lambda: self.site_pin,
            fetch_site=self.fetch_site,
        )

    async def fetch_site(self, url: str) -> bytes | None:
        self.site_asked.append(url)
        if self.site_down is not None:
            raise self.site_down
        return self.site.get(url.removeprefix("https://growbot.dev/"))

    def later(self, **kw: float) -> None:
        self.now += timedelta(**kw)


# -- the pin and the path rule ---------------------------------------------------------------


def test_read_pin(tmp_path: Path) -> None:
    (tmp_path / "upstream.json").write_text(
        json.dumps({"repo": "https://github.com/britcruise9/GrowBot", "commit": PIN})
    )
    pin = read_pin(tmp_path)
    assert pin == Pin("britcruise9", "GrowBot", PIN)
    assert pin is not None
    assert pin.url == "https://github.com/britcruise9/GrowBot"
    assert pin.slug == "britcruise9/GrowBot"


@pytest.mark.parametrize(
    "body",
    [
        None,
        "not json",
        "[]",
        json.dumps({"repo": 1, "commit": PIN}),
        json.dumps({"repo": "https://evil.example/a/b", "commit": PIN}),
        json.dumps({"repo": "https://github.com/a/b", "commit": "HEAD"}),
    ],
)
def test_read_pin_refuses_what_sync_does_not_write(tmp_path: Path, body: str | None) -> None:
    if body is not None:
        (tmp_path / "upstream.json").write_text(body)
    assert read_pin(tmp_path) is None


def test_read_pin_drops_a_git_suffix(tmp_path: Path) -> None:
    (tmp_path / "upstream.json").write_text(
        json.dumps({"repo": "https://github.com/britcruise9/GrowBot.git", "commit": PIN})
    )
    assert read_pin(tmp_path) == Pin("britcruise9", "GrowBot", PIN)


@pytest.mark.parametrize(
    ("path", "want"),
    [
        ("app/policies/diy-v1/walk_fwd.json", True),
        ("app/policies/spin-v4-0911.json", True),
        ("app/policy_85mm.json", True),
        ("policy/forward/forward_85mm.json", True),
        ("policies/forward-no-gyro.json", True),
        ("policies/index.json", False),
        ("policies/README.md", False),
        ("app/growbot_policy.js", False),
        ("app/policy-residual.mjs", False),
        ("app/v3/policy_x.json", False),
        ("policy/Harsh_policies/DR_RMA_EXPORT/DR_RMA_checkpoint/step_1310720.pkl", False),
        ("app/v3/body.json", False),
    ],
)
def test_is_policy_path(path: str, want: bool) -> None:
    assert is_policy_path(path) is want


# -- the check -------------------------------------------------------------------------------


def test_up_to_date_costs_one_feed_read_and_no_notification() -> None:
    box = Box()
    status = asyncio.run(box.watch().check())
    assert status.state == "current"
    assert status.head == PIN
    assert status.policies == []
    assert box.asked == ["https://github.com/britcruise9/GrowBot/commits/main.atom"]
    assert box.notes == []
    assert box.stored is not None


def test_new_policies_are_listed_and_notified_once() -> None:
    box = Box()
    box.feed = feed((NEW, "normal-spin: retune cw"), ("a" * 40, "diy-v2"), (PIN, "live copy"))
    watch = box.watch()
    status = asyncio.run(watch.check())
    assert status.state == "behind"
    assert status.ahead_by == 2
    assert [(p.path, p.change) for p in status.policies or []] == [
        ("app/policies/diy-v2/walk_fwd.json", "new"),
        ("app/policies/normal-spin-1005/cw.json", "changed"),
        ("app/policy_drrma.json", "removed"),
        ("policy/forward/forward_90mm.json", "renamed"),
    ]
    assert status.policies is not None
    assert status.policies[3].previous_path == "policy/forward/forward_85mm.json"
    assert status.other_files == 3
    assert [c.title for c in status.commits] == ["normal-spin: retune cw", "policies: diy-v2 walk"]
    assert status.compare_url.endswith(f"/compare/{PIN[:12]}...{NEW[:12]}")
    assert box.asked[-1] == (
        f"https://api.github.com/repos/britcruise9/GrowBot/compare/{PIN}...{NEW}"
    )
    assert len(box.notes) == 1
    title, body = box.notes[0]
    assert title == "New GrowBot walks and spins"
    assert "Upstream has 4 body policies that differ from your robot's" in body
    assert "diy-v2/walk_fwd.json, normal-spin-1005/cw.json, policy_drrma.json and 1 more" in body
    assert "Ops → Update" in body

    # The next scheduled check reuses the answered compare and does not notify again.
    box.later(hours=13)
    asked = len(box.asked)
    again = asyncio.run(watch.check())
    assert again.policies == status.policies
    assert box.asked[asked:] == ["https://github.com/britcruise9/GrowBot/commits/main.atom"]
    assert len(box.notes) == 1


def test_one_policy_reads_singular() -> None:
    box = Box()
    box.feed = feed((NEW, "x"), (PIN, "y"))
    box.compare = compare([{"filename": "app/policies/x/walk.json", "status": "added"}], 1)
    asyncio.run(box.watch().check())
    assert (
        "Upstream has 1 body policy that differs from your robot's: x/walk.json."
        in (box.notes[0][1])
    )


def test_moved_without_policies_does_not_notify() -> None:
    box = Box()
    box.feed = feed((NEW, "readme"), (PIN, "y"))
    box.compare = compare([{"filename": "README.md", "status": "modified"}], 1)
    status = asyncio.run(box.watch().check())
    assert status.state == "behind"
    assert status.policies == []
    assert box.notes == []


def test_a_newer_upstream_notifies_again() -> None:
    box = Box()
    box.feed = feed((NEW, "x"), (PIN, "y"))
    watch = box.watch()
    asyncio.run(watch.check())
    newer = "b" * 40
    box.feed = feed((newer, "z"), (NEW, "x"), (PIN, "y"))
    box.later(hours=13)
    status = asyncio.run(watch.check())
    assert status.head == newer
    assert status.notified_head == newer
    assert len(box.notes) == 2


def test_check_now_is_throttled_and_the_schedule_skips_a_fresh_result() -> None:
    box = Box()
    watch = box.watch()
    asyncio.run(watch.check())
    asked = len(box.asked)
    box.later(seconds=30)
    asyncio.run(watch.check(force=True))
    box.later(hours=1)
    asyncio.run(watch.check())
    assert len(box.asked) == asked
    asyncio.run(watch.check(force=True))
    assert len(box.asked) == asked + 1


def test_compare_failure_still_says_upstream_moved_from_the_feed() -> None:
    box = Box()
    box.feed = feed((NEW, "two"), ("a" * 40, "one"), (PIN, "pin"))
    box.compare = RuntimeError("403 rate limited")
    status = asyncio.run(box.watch().check())
    assert status.state == "behind"
    assert status.policies is None
    assert status.ahead_by == 2
    assert [c.title for c in status.commits] == ["two", "one"]
    assert "wouldn't list the changed files" in status.error
    assert box.notes == []


def test_compare_failure_with_the_pin_off_the_feed() -> None:
    box = Box()
    box.feed = feed((NEW, "two"))
    box.compare = b"not json"
    status = asyncio.run(box.watch().check())
    assert status.ahead_by is None
    assert [c.sha for c in status.commits] == [NEW]


@pytest.mark.parametrize(
    "answer",
    [json.dumps({"message": "Not Found"}).encode(), b"[]"],
)
def test_compare_without_a_file_list_is_unreadable(answer: bytes) -> None:
    box = Box()
    box.feed = feed((NEW, "x"), (PIN, "y"))
    box.compare = answer
    status = asyncio.run(box.watch().check())
    assert status.policies is None


def test_a_failed_feed_keeps_the_last_good_result() -> None:
    box = Box()
    box.feed = feed((NEW, "x"), (PIN, "y"))
    watch = box.watch()
    good = asyncio.run(watch.check())
    box.feed = RuntimeError("down")
    box.later(hours=13)
    status = asyncio.run(watch.check())
    assert status.policies == good.policies
    assert status.head == NEW
    assert status.checked_at == box.now
    assert status.error.startswith("GitHub didn't answer")
    assert len(box.notes) == 1


def test_a_failed_first_check_is_unknown() -> None:
    box = Box()
    box.feed = RuntimeError("down")
    status = asyncio.run(box.watch().check())
    assert status.state == "unknown"
    assert status.pinned == PIN
    assert status.error


def test_an_empty_feed_is_a_failed_check() -> None:
    box = Box()
    box.feed = feed()
    status = asyncio.run(box.watch().check())
    assert status.state == "unknown"
    assert "empty" in status.error


def test_no_pin_says_so() -> None:
    box = Box(pin=None)
    status = asyncio.run(box.watch().check())
    assert status.state == "unknown"
    assert "Ops → Update" in status.error
    assert box.asked == []


def test_a_garbled_stored_result_reads_as_never_checked() -> None:
    box = Box()
    box.stored = {"state": "sideways"}
    assert asyncio.run(box.watch().last()).checked_at is None
    box.stored = "nope"
    assert asyncio.run(box.watch().last()).state == "unknown"


def test_the_loop_survives_a_failing_check(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class Boom:
        async def check(self) -> None:
            calls.append("check")
            raise RuntimeError("boom")

    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) > 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(upstream.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(upstream.run_upstream_loop(Boom(), first_delay=5))  # type: ignore[arg-type]
    assert sleeps == [5, 3600.0, 3600.0]
    assert calls == ["check", "check"]


# -- the routes ------------------------------------------------------------------------------


def _app(box: Box | None, *, auth: bool = True) -> FastAPI:
    app = FastAPI()
    app.include_router(growbot_upstream.router, prefix="/api")
    app.include_router(growbot_upstream.debug_router, prefix="/api")
    if box is not None:
        app.state.growbot_upstream = box.watch()
    app.dependency_overrides[owner_only] = (lambda: OWNER) if auth else _refuse
    app.dependency_overrides[current_debug_principal] = (lambda: DEBUG) if auth else _refuse
    return app


def _refuse() -> PrincipalInfo:
    raise HTTPException(status_code=401, detail="unauthorized")


@pytest.mark.parametrize("base", ["/api/growbot/upstream", "/api/debug/growbot/upstream"])
def test_routes_read_and_check(base: str) -> None:
    box = Box()
    box.feed = feed((NEW, "x"), (PIN, "y"))
    client = TestClient(_app(box))
    assert client.get(base).json()["checked_at"] is None
    checked = client.post(f"{base}/check").json()
    assert checked["state"] == "behind"
    assert len(checked["policies"]) == 4
    assert client.get(base).json()["head"] == NEW


def test_routes_say_when_the_watch_is_not_running() -> None:
    client = TestClient(_app(None))
    assert client.get("/api/growbot/upstream").status_code == 503
    assert client.post("/api/debug/growbot/upstream/check").status_code == 503


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/growbot/upstream"),
        ("POST", "/api/growbot/upstream/check"),
        ("GET", "/api/debug/growbot/upstream"),
        ("POST", "/api/debug/growbot/upstream/check"),
        ("POST", "/api/growbot/upstream/site"),
        ("POST", "/api/debug/growbot/upstream/site"),
    ],
)
def test_routes_need_the_owner_or_a_debug_token(method: str, path: str) -> None:
    box = Box()
    r = TestClient(_app(box, auth=False)).request(method, path)
    assert r.status_code == 401
    assert box.asked == []


def test_short_names_keep_where_a_contributor_export_lives() -> None:
    assert upstream._short("app/policies/diy-v1/walk_fwd.json") == "diy-v1/walk_fwd.json"
    assert upstream._short("app/policy_85mm.json") == "policy_85mm.json"
    assert upstream._short("policies/forward-no-gyro.json") == "forward-no-gyro.json"
    assert upstream._short("policy/forward/forward_85mm.json") == "policy/forward/forward_85mm.json"


# -- what the reviews asked for --------------------------------------------------------------


def test_a_new_pin_is_checked_at_once() -> None:
    box = Box()
    box.feed = feed((NEW, "x"), (PIN, "y"))
    watch = box.watch()
    assert asyncio.run(watch.check()).state == "behind"
    # The sync landed and Ops -> Update brought the new pin: the next wake answers it.
    box.pin = Pin("britcruise9", "GrowBot", NEW)
    box.later(minutes=5)
    status = asyncio.run(watch.check())
    assert status.state == "current"
    assert status.pinned == NEW


def test_a_failed_check_is_retried_within_the_hour() -> None:
    box = Box()
    box.feed = RuntimeError("down")
    watch = box.watch()
    asyncio.run(watch.check())
    box.feed = feed((PIN, "y"))
    box.later(minutes=30)
    assert asyncio.run(watch.check()).state == "unknown"
    box.later(minutes=31)
    assert asyncio.run(watch.check()).state == "current"


def test_a_failed_compare_is_not_asked_again_on_every_tap() -> None:
    box = Box()
    box.feed = feed((NEW, "x"), (PIN, "y"))
    box.compare = RuntimeError("403")
    watch = box.watch()
    asyncio.run(watch.check())
    compares = lambda: [u for u in box.asked if "api.github.com" in u]  # noqa: E731
    assert len(compares()) == 1
    for _ in range(5):
        box.later(minutes=2)
        asyncio.run(watch.check(force=True))
    assert len(compares()) == 1
    box.compare = compare(FILES)
    box.later(minutes=30)
    status = asyncio.run(watch.check(force=True))
    assert len(compares()) == 2
    assert status.policies is not None
    assert status.error == ""


def test_a_compare_at_githubs_cap_is_not_trusted() -> None:
    box = Box()
    box.feed = feed((NEW, "x"), (PIN, "y"))
    many = [{"filename": f"policy/x/step_{i}.pkl", "status": "added"} for i in range(300)]
    box.compare = compare(many)
    status = asyncio.run(box.watch().check())
    assert status.policies is None
    assert "too much for GitHub to list" in status.error
    assert box.notes == []


def test_a_pin_gone_from_upstream_says_a_sync_is_needed() -> None:
    from jbrain.web.fetch import WebFetchError

    box = Box()
    box.feed = feed((NEW, "x"))
    box.compare = WebFetchError("not found", status=404)
    status = asyncio.run(box.watch().check())
    assert "can't compare your copy" in status.error
    assert status.compare_final


def test_a_notification_nobody_heard_is_sent_again() -> None:
    box = Box()
    box.feed = feed((NEW, "x"), (PIN, "y"))
    box.heard = False
    watch = box.watch()
    assert asyncio.run(watch.check()).notified_head is None
    box.heard = True
    box.later(hours=13)
    assert asyncio.run(watch.check()).notified_head == NEW
    box.later(hours=13)
    asyncio.run(watch.check())
    assert len(box.notes) == 2


def test_concurrent_checks_share_one_round_trip() -> None:
    box = Box()
    box.feed = feed((NEW, "x"), (PIN, "y"))
    watch = box.watch()

    async def both() -> None:
        await asyncio.gather(watch.check(force=True), watch.check(force=True))

    asyncio.run(both())
    assert len([u for u in box.asked if "api.github.com" in u]) == 1
    assert len(box.notes) == 1


def test_a_feed_entry_without_a_commit_link_does_not_shift_the_titles() -> None:
    box = Box()
    raw = feed((NEW, "two"), ("a" * 40, "one"), (PIN, "pin")).replace(
        b"/commit/" + b"a" * 40, b"/releases/v2"
    )
    box.feed = raw
    box.compare = RuntimeError("down")
    status = asyncio.run(box.watch().check())
    assert [(c.sha, c.title) for c in status.commits] == [(NEW, "two")]
    assert status.ahead_by == 1


def test_upstream_names_are_tamed_in_the_notification() -> None:
    box = Box()
    box.feed = feed((NEW, "x"), (PIN, "y"))
    box.compare = compare(
        [{"filename": "policy/Visit evil.example <now> " + "x" * 300 + ".json", "status": "added"}]
    )
    status = asyncio.run(box.watch().check())
    assert status.policies is not None
    assert len(status.policies[0].path) == upstream.MAX_PATH
    body = box.notes[0][1]
    assert " evil" not in body and "<" not in body
    assert "policy/Visit_evil.example__now__xxx" in body
    assert "..." in body


@pytest.mark.parametrize(
    ("repo", "commit"),
    [
        ("https://github.com/britcruise9/GrowBot", PIN + "\n"),
        ("https://github.com/britcruise9/GrowBot\n", PIN),
        ("https://github.com/britcruise9/..", PIN),
    ],
)
def test_read_pin_wants_the_whole_value(tmp_path: Path, repo: str, commit: str) -> None:
    (tmp_path / "upstream.json").write_text(json.dumps({"repo": repo, "commit": commit}))
    assert read_pin(tmp_path) is None


def test_a_final_compare_failure_is_not_asked_again() -> None:
    box = Box()
    box.feed = feed((NEW, "x"), (PIN, "y"))
    box.compare = compare([{"filename": f"f{i}", "status": "added"} for i in range(300)])
    watch = box.watch()
    first = asyncio.run(watch.check())
    assert first.compare_final
    for hours in (1, 2, 13, 26):
        box.later(hours=hours)
        again = asyncio.run(watch.check())
        assert "too much" in again.error
    assert len([u for u in box.asked if "api.github.com" in u]) == 1


def test_a_long_way_behind_still_lists_policies() -> None:
    box = Box()
    box.feed = feed((NEW, "x"), (PIN, "y"))
    data = json.loads(compare(FILES, ahead=260))
    data["commits"] = data["commits"][:2] * 125
    box.compare = json.dumps(data).encode()
    status = asyncio.run(box.watch().check())
    assert status.ahead_by == 260
    assert status.policies is not None and len(status.policies) == 4
    assert len(status.commits) == upstream.MAX_COMMITS


def test_a_failed_save_after_telling_the_owner_is_logged() -> None:
    box = Box()
    box.feed = feed((NEW, "x"), (PIN, "y"))
    saves = 0
    real = box.save

    async def save(record: dict[str, object]) -> None:
        nonlocal saves
        saves += 1
        if saves == 2:
            raise RuntimeError("db down")
        await real(record)

    box.save = save  # type: ignore[method-assign]
    status = asyncio.run(box.watch().check())
    assert status.notified_head == NEW
    assert len(box.notes) == 1


# -- growbot.dev itself (plan U5) ------------------------------------------------------------


def test_the_site_read_is_off_until_the_owner_turns_it_on() -> None:
    box = Box()
    status = asyncio.run(box.watch().check())
    assert status.site_on is False and status.site_files is None and box.site_asked == []


def test_an_unchanged_site_is_read_whole_and_tells_nobody() -> None:
    box = Box()
    status = asyncio.run(box.watch().set_site(True))
    assert status.site_on is True and status.site_files == [] and box.notes == []
    asked = {u.removeprefix("https://growbot.dev/") for u in box.site_asked}
    # The page, every module it loads, the built-from files; never what the box doesn't take,
    # nor anything off the site.
    assert asked == {"v3/next.html", "v3/stage.js", "v3/dep.mjs", "parts.js", "policies/x.json"}
    assert all(u.startswith("https://growbot.dev/") for u in box.site_asked)
    # Still on at the next scheduled check, which reads it again.
    box.later(hours=13)
    box.site_asked = []
    status = asyncio.run(box.watch().check())
    assert status.site_on is True and box.site_asked


def test_a_changed_site_notifies_once_per_set_of_files() -> None:
    box = Box()
    box.site["v3/next.html"] = SITE["v3/next.html"] + b'<script src="/v3/new.js"></script>'
    box.site["v3/new.js"] = b"new"
    del box.site["v3/stage.js"]
    status = asyncio.run(box.watch().set_site(True))
    assert [(f.path, f.change) for f in status.site_files or []] == [
        ("v3/new.js", "new"),
        ("v3/next.html", "changed"),
        ("v3/stage.js", "gone"),
    ]
    assert len(box.notes) == 1
    title, body = box.notes[0]
    assert title == "growbot.dev has changed" and "3 files that differ" in body
    box.later(hours=13)
    asyncio.run(box.watch().check())
    assert len(box.notes) == 1
    # The same file moving again is news again.
    box.site["v3/new.js"] = b"newer"
    box.later(hours=13)
    asyncio.run(box.watch().check())
    assert len(box.notes) == 2


def test_a_site_that_fails_keeps_what_it_last_found() -> None:
    box = Box()
    box.site["parts.js"] = b"changed"
    found = asyncio.run(box.watch().set_site(True)).site_files
    box.site_down = RuntimeError("down")
    box.later(hours=13)
    status = asyncio.run(box.watch().check())
    assert status.site_files == found and "didn't answer" in status.site_error
    box.site_down = None
    box.site_pin = None
    box.later(hours=13)
    status = asyncio.run(box.watch().check())
    assert "can't read which growbot.dev files" in status.site_error


def test_turning_the_site_read_off_forgets_it() -> None:
    box = Box()
    box.site["parts.js"] = b"changed"
    asyncio.run(box.watch().set_site(True))
    status = asyncio.run(box.watch().set_site(False))
    assert status.site_on is False and status.site_files is None
    box.site_asked = []
    box.later(hours=13)
    asyncio.run(box.watch().check())
    assert box.site_asked == []


def test_a_site_without_the_creatures_page_is_unreadable() -> None:
    async def none(url: str) -> bytes | None:
        return None

    async def app_page(url: str) -> bytes | None:
        return b"<!DOCTYPE html><html>app</html>"

    with pytest.raises(SiteUnreadable):
        asyncio.run(site_changes(site_pin(), none))
    # An app page answered for every path counts as no module at all.
    got = asyncio.run(site_changes(site_pin(), app_page))
    assert [(f.path, f.change) for f in got] == [
        ("v3/next.html", "changed"),
        ("v3/stage.js", "gone"),
    ]


def test_a_site_that_lists_endless_modules_is_unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(upstream_site, "MAX_FILES", 3)
    with pytest.raises(SiteUnreadable):
        asyncio.run(site_changes(site_pin(), Box().fetch_site))


def test_read_site_pin(tmp_path: Path) -> None:
    pin = {
        "github_files": [{"path": "a.js", "sha256": "1"}, {"path": "v3/next.html", "sha256": "2"}],
        "live": {"files": [{"path": "v3/next.html", "sha256": "3"}], "not_taken": ["x.js", 4]},
    }
    (tmp_path / "upstream.json").write_text(json.dumps(pin))
    got = read_site_pin(tmp_path)
    assert got == SitePin(
        {"a.js": "1", "v3/next.html": "3"}, frozenset({"v3/next.html"}), frozenset({"x.js"})
    )
    for bad in (
        [],
        {"github_files": {}, "live": {}},
        {**pin, "live": {"files": []}},
        {**pin, "github_files": ["x"]},
        {**pin, "github_files": [{"path": 1, "sha256": "1"}]},
    ):
        (tmp_path / "upstream.json").write_text(json.dumps(bad))
        assert read_site_pin(tmp_path) is None
    (tmp_path / "upstream.json").write_text("{")
    assert read_site_pin(tmp_path) is None


def test_the_committed_pin_reads_and_skips_what_the_box_never_takes() -> None:
    pin = read_site_pin(Path(__file__).resolve().parents[3] / "growbot" / "patches")
    assert pin is not None and "v3/next.html" in pin.built and "v3/next.html" in pin.live
    assert {"gb-attr.js", "v3/mespeak.js", "_vercel/insights/script.js"} <= pin.not_taken


@pytest.mark.parametrize(
    ("ref", "want"),
    [
        ("/v3/x.js?v=2#a", "v3/x.js"),
        ("./y.mjs", "v3/y.mjs"),
        ("../../z.js", "z.js"),
        ("//cdn.example/x.js", None),
        ("https://x/y.js", None),
        ("/v3/pic.png", None),
        ("/v3/a b.js", None),
        ("..\\..\\etc.js", None),
        ("%2e%2e/x.js", None),
        ("javascript:x.js", None),
        ("data:text/javascript,x.js", None),
        ("/../../../v3/w.js", "v3/w.js"),
        ("/" + "a" * 198 + ".js", None),
    ],
)
def test_a_site_reference_resolves_inside_the_site_or_not_at_all(
    ref: str, want: str | None
) -> None:
    assert upstream_site._resolve("v3/next.html", ref) == want


@pytest.mark.parametrize("base", ["/api/growbot/upstream", "/api/debug/growbot/upstream"])
def test_the_site_read_is_switched_from_the_body_tab_or_the_console(base: str) -> None:
    box = Box()
    client = TestClient(_app(box))
    on = client.post(f"{base}/site", json={"on": True}).json()
    assert on["site_on"] is True and on["site_files"] == []
    assert client.post(f"{base}/site", json={"on": False}).json()["site_on"] is False
    assert client.post(f"{base}/site", json={}).status_code == 422


def test_reading_references_stays_linear_on_hostile_text() -> None:
    hostile = (
        "import " * 100_000
        + "<script " * 100_000
        + '"<script src="'
        + "a" * 200_000
        + '\n.src="'
        + "a.js?" * 100_000
        + '\nimport {a} from "./ok.js"'
    )
    start = time.monotonic()
    found = upstream_site.referenced("v3/next.html", hostile)
    assert time.monotonic() - start < 2.0
    assert found == {"v3/a.js", "v3/ok.js"}


def test_a_site_too_slow_to_read_is_given_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(upstream, "READ_DEADLINE_S", 0.05)
    box = Box()

    async def slow(url: str) -> bytes | None:
        await asyncio.sleep(1)
        return None

    box.fetch_site = slow  # type: ignore[method-assign]
    status = asyncio.run(box.watch().set_site(True))
    assert "too slow" in status.site_error and status.site_files is None


class _Fetcher:
    """Only `fetch_file`: the read never reaches `fetch` (a cloud fallback) or `fetch_bytes`."""

    def __init__(self, answer: FetchedFile | WebFetchError) -> None:
        self.answer = answer
        self.asked: list[tuple[str, int, int]] = []

    async def fetch_file(self, url: str, *, max_bytes: int, page_bytes: int) -> FetchedFile:
        self.asked.append((url, max_bytes, page_bytes))
        if isinstance(self.answer, WebFetchError):
            raise self.answer
        return self.answer


def _got(url: str, *, truncated: bool = False) -> FetchedFile:
    return FetchedFile("text/javascript", b"x", truncated, url, "")


def test_the_site_fetch_stays_on_growbot_dev_and_refuses_a_cut_file() -> None:
    url = "https://growbot.dev/v3/a.js"

    def run(answer: FetchedFile | WebFetchError) -> bytes | None:
        fetcher = _Fetcher(answer)
        fetch = _growbot_site_fetch(cast(WebFetcher, fetcher))

        async def once() -> bytes | None:
            return await fetch(url)

        got = asyncio.run(once())
        assert fetcher.asked == [(url, upstream_site.MAX_FILE_BYTES, upstream_site.MAX_FILE_BYTES)]
        return got

    assert run(_got(url)) == b"x"
    assert run(WebFetchError("gone", status=404)) is None
    with pytest.raises(WebFetchError):
        run(WebFetchError("down", status=500))
    for off in (
        "https://evil.example/v3/a.js",
        "http://growbot.dev/v3/a.js",
        "https://growbot.dev.evil/x",
    ):
        with pytest.raises(SiteUnreadable, match="somewhere else"):
            run(_got(off))
    with pytest.raises(SiteUnreadable, match="bigger"):
        run(_got(url, truncated=True))
