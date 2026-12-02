#!/usr/bin/env python3
"""Keep the Daily dashboard on an hourly cadence.

GitHub's public scheduler creates `.github/workflows/daily.yml` only a few
times a day and never records the dropped hours as skipped runs. The cron
entry is only a kickstart. After a run begins, this script waits until an
hour after that run was created and dispatches the next one with the job's
GITHUB_TOKEN (workflow_dispatch is allowed for that token).

Commands:
  gate       print rebuild=true/false for the workflow
  chain      sleep until the next hour, then dispatch unless another run will
  self-test  check the timing decisions locally
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

INTERVAL = timedelta(hours=1)
# A run that was only waiting behind one that just rebuilt should not fetch
# everything again. 50 minutes leaves the steady hourly path (previous run
# created ~60 minutes ago) doing a real rebuild.
SKIP_REBUILD_WITHIN = timedelta(minutes=50)
MAX_SLEEP = timedelta(minutes=70)
ACTIVE_STATUSES = (
    "queued",
    "in_progress",
    "pending",
    "waiting",
    "requested",
)
UPSTREAM = "liuchiwai0101/News"
WORKFLOW = "daily.yml"


class GitHubError(Exception):
    pass


def parse_github_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def sleep_seconds(now: datetime, created_at: datetime | None) -> int:
    """Seconds until an hour after this run was created.

    A missing timestamp sleeps a full hour so a parse failure cannot dispatch
    in a tight loop. A clock skew that would wait longer than MAX_SLEEP is capped.
    """
    if created_at is None:
        return int(INTERVAL.total_seconds())
    delay = (created_at + INTERVAL - now).total_seconds()
    if delay < 0:
        return 0
    return int(min(delay, MAX_SLEEP.total_seconds()))


def should_skip_rebuild(
    now: datetime,
    current_created: datetime | None,
    previous: dict | None,
) -> bool:
    """Skip the fetch when this run was queued behind a fresh success."""
    if previous is None or current_created is None:
        return False
    if previous.get("conclusion") != "success":
        return False
    prev_created = previous.get("created_at")
    if not isinstance(prev_created, datetime) or prev_created >= current_created:
        return False
    return (now - prev_created) < SKIP_REBUILD_WITHIN


def should_dispatch(
    current_id: int,
    current_created: datetime | None,
    active_runs: list[dict],
    completed_runs: list[dict],
) -> bool:
    """Hand the chain to another run when one is already waiting or newer."""
    if any(run["id"] != current_id for run in active_runs):
        return False
    if current_created is None:
        return True
    for run in completed_runs:
        if run["id"] == current_id:
            continue
        created = run.get("created_at")
        if isinstance(created, datetime) and created > current_created:
            return False
    return True


def latest_other(runs: list[dict], current_id: int) -> dict | None:
    best = None
    for run in runs:
        if run["id"] == current_id or not isinstance(run.get("created_at"), datetime):
            continue
        if best is None or run["created_at"] > best["created_at"]:
            best = run
    return best


def normalize_run(raw: dict) -> dict:
    return {
        "id": int(raw["id"]),
        "created_at": parse_github_time(raw.get("created_at")),
        "updated_at": parse_github_time(raw.get("updated_at")),
        "conclusion": raw.get("conclusion"),
        "status": raw.get("status"),
    }


class GitHubClient:
    def __init__(self, token: str, repo: str, api: str) -> None:
        self.token = token
        self.repo = repo
        self.api = api.rstrip("/")

    def _request(self, method: str, url: str, body: dict | None = None, retries: int = 3):
        data = None if body is None else json.dumps(body).encode()
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "news-daily-dashboard",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        last_error: Exception | None = None
        for attempt in range(retries):
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return resp.status, resp.read()
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")
                if exc.code in (502, 503, 504) and attempt + 1 < retries:
                    time.sleep(5)
                    continue
                raise GitHubError(f"HTTP {exc.code} {detail[:300]}") from None
            except urllib.error.URLError as exc:
                last_error = exc
                if attempt + 1 < retries:
                    time.sleep(5)
                    continue
                raise GitHubError(f"network error: {getattr(exc, 'reason', exc)}") from None
        raise GitHubError(f"network error: {last_error}")

    def get_run(self, run_id: int) -> dict:
        status, raw = self._request(
            "GET", f"{self.api}/repos/{self.repo}/actions/runs/{run_id}", retries=2
        )
        if status != 200:
            raise GitHubError(f"HTTP {status} reading run {run_id}")
        return normalize_run(json.loads(raw.decode()))

    def list_recent(self) -> list[dict]:
        url = (
            f"{self.api}/repos/{self.repo}/actions/workflows/{WORKFLOW}/runs"
            "?per_page=20"
        )
        code, raw = self._request("GET", url, retries=2)
        if code != 200:
            raise GitHubError(f"HTTP {code} listing workflow runs")
        payload = json.loads(raw.decode())
        return [normalize_run(item) for item in payload.get("workflow_runs") or []]

    def dispatch_main(self) -> int:
        code, _raw = self._request(
            "POST",
            f"{self.api}/repos/{self.repo}/actions/workflows/{WORKFLOW}/dispatches",
            {"ref": "main"},
        )
        if code not in (204, 200, 201):
            raise GitHubError(f"HTTP {code} dispatching {WORKFLOW}")
        return code


def set_output(name: str, value: str) -> None:
    print(f"{name}={value}", flush=True)
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{name}={value}\n")


def require_env() -> tuple[str, str, int, str]:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY") or ""
    run_raw = os.environ.get("GITHUB_RUN_ID") or ""
    api = os.environ.get("GITHUB_API_URL") or "https://api.github.com"
    if not token:
        raise GitHubError("GITHUB_TOKEN is not set")
    if not repo or not run_raw:
        raise GitHubError("GITHUB_REPOSITORY and GITHUB_RUN_ID are required")
    return token, repo, int(run_raw), api


def allow_chain() -> bool:
    repo = os.environ.get("GITHUB_REPOSITORY") or ""
    ref = os.environ.get("GITHUB_REF") or ""
    if repo != UPSTREAM:
        print(f"chain: {repo or '(unset)'} is not {UPSTREAM}; not dispatching", flush=True)
        return False
    if ref != "refs/heads/main":
        print(f"chain: {ref or '(unset)'} is not refs/heads/main; not dispatching", flush=True)
        return False
    return True


def cmd_gate() -> None:
    try:
        token, repo, run_id, api = require_env()
        client = GitHubClient(token, repo, api)
        current = client.get_run(run_id)
        completed = [
            run for run in client.list_recent() if run.get("status") == "completed"
        ]
        previous = latest_other(completed, run_id)
        now = datetime.now(timezone.utc)
        skip = should_skip_rebuild(now, current.get("created_at"), previous)
    except Exception as exc:
        print(f"gate: check failed ({exc}); rebuilding", flush=True)
        set_output("rebuild", "true")
        return
    if skip and previous is not None:
        print(
            "gate: skipping rebuild; a successful run started "
            f"{previous['created_at'].isoformat()} and this one was waiting behind it",
            flush=True,
        )
    else:
        print("gate: rebuilding", flush=True)
    set_output("rebuild", "false" if skip else "true")


def sleep_until_next(seconds: int, created_at: datetime | None) -> None:
    if seconds <= 0:
        print("chain: this run is already an hour old; dispatching now", flush=True)
        return
    target = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    created = created_at.isoformat() if created_at else "unknown"
    print(
        f"chain: run created {created}; sleeping {seconds}s until about {target.isoformat()}",
        flush=True,
    )
    remaining = seconds
    while remaining > 0:
        chunk = min(remaining, 600)
        time.sleep(chunk)
        remaining -= chunk
        if remaining:
            print(f"chain: {remaining}s left before dispatch", flush=True)


def cmd_chain() -> None:
    if not allow_chain():
        return
    token, repo, run_id, api = require_env()
    client = GitHubClient(token, repo, api)
    current = client.get_run(run_id)
    created_at = current.get("created_at")
    sleep_until_next(sleep_seconds(datetime.now(timezone.utc), created_at), created_at)
    recent = client.list_recent()
    active = [
        run
        for run in recent
        if run["id"] != run_id and run.get("status") in ACTIVE_STATUSES
    ]
    completed = [run for run in recent if run.get("status") == "completed"]
    if not should_dispatch(run_id, created_at, active, completed):
        print("chain: another run will carry the hourly chain; not dispatching", flush=True)
        return
    code = client.dispatch_main()
    print(f"chain: dispatched {WORKFLOW} on main (HTTP {code})", flush=True)


def self_test() -> None:
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    created = now - timedelta(minutes=10)
    assert sleep_seconds(now, created) == 50 * 60
    assert sleep_seconds(now, now - timedelta(hours=2)) == 0
    assert sleep_seconds(now, None) == 60 * 60
    assert sleep_seconds(now, now + timedelta(minutes=30)) == int(MAX_SLEEP.total_seconds())

    previous = {
        "id": 1,
        "created_at": now - timedelta(minutes=10),
        "conclusion": "success",
    }
    assert should_skip_rebuild(now, now - timedelta(minutes=5), previous)
    assert not should_skip_rebuild(
        now,
        now - timedelta(minutes=5),
        {**previous, "created_at": now - timedelta(minutes=60)},
    )
    assert not should_skip_rebuild(
        now,
        now - timedelta(minutes=5),
        {**previous, "conclusion": "failure"},
    )
    assert not should_skip_rebuild(now, now, None)
    # Steady state: the previous run was created an hour ago.
    assert not should_skip_rebuild(
        now,
        now,
        {"id": 1, "created_at": now - INTERVAL, "conclusion": "success"},
    )

    current_id = 10
    current_created = now - timedelta(minutes=5)
    assert should_dispatch(current_id, current_created, [{"id": current_id}], [])
    assert not should_dispatch(
        current_id,
        current_created,
        [{"id": current_id}, {"id": 11}],
        [],
    )
    assert not should_dispatch(
        current_id,
        current_created,
        [],
        [{"id": 12, "created_at": now}],
    )
    assert should_dispatch(
        current_id,
        current_created,
        [],
        [{"id": 9, "created_at": now - timedelta(hours=2), "conclusion": "success"}],
    )
    assert latest_other(
        [
            {"id": 9, "created_at": now - timedelta(hours=2)},
            {"id": 10, "created_at": now},
            {"id": 8, "created_at": now - timedelta(hours=3)},
        ],
        10,
    )["id"] == 9
    print("self-test ok")


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "self-test":
        self_test()
        return 0
    if cmd == "gate":
        cmd_gate()
        return 0
    if cmd == "chain":
        cmd_chain()
        return 0
    print("usage: schedule_next_run.py gate|chain|self-test", file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except GitHubError as exc:
        print(f"schedule_next_run: {exc}", file=sys.stderr)
        sys.exit(1)
