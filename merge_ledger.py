"""Report public pull requests outside a GitHub user's own repositories."""

from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import date, datetime, timezone
from statistics import median

SEARCH = "https://api.github.com/search/issues"
Fetch = Callable[[str, int], dict]


class ReportError(Exception):
    """The search could not produce a complete report."""


def owner(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", value):
        raise argparse.ArgumentTypeError("enter a GitHub login without @ or a URL")
    return value


def utc(instant: datetime) -> str:
    return instant.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def year_ago(when: datetime) -> datetime:
    try:
        return when.replace(year=when.year - 1)
    except ValueError:  # February 29
        return when.replace(year=when.year - 1, day=28)


def github(query: str, page: int, *, use_gh: bool = False) -> dict:
    params = urllib.parse.urlencode(
        dict(q=query, per_page=100, page=page, sort="created", order="desc")
    )
    if use_gh:
        result = subprocess.run(
            ["gh", "api", "--hostname", "github.com", f"search/issues?{params}"],
            capture_output=True,
            timeout=45,
        )
        if result.returncode:
            raise ReportError(result.stderr.decode(errors="replace").strip() or "gh api failed")
        return json.loads(result.stdout)
    request = urllib.request.Request(
        f"{SEARCH}?{params}",
        headers={"User-Agent": "merge-ledger", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 422:
            raise ReportError("GitHub rejected the search. Check the login and dates.") from error
        headers = error.headers or {}
        if error.code == 429 or (
            error.code == 403
            and (
                "rate limit" in str(error.reason).lower()
                or headers.get("X-RateLimit-Remaining") == "0"
                or "Retry-After" in headers
            )
        ):
            raise ReportError("GitHub rate limit reached. Wait for the limit to reset.") from error
        if error.code == 403:
            raise ReportError("GitHub denied the search request.") from error
        raise


def pr_keys(row: dict) -> tuple[str | int, ...]:
    """The issue ID survives a repository rename. Also check URLs when an ID is absent."""
    url = row["html_url"].casefold()
    issue_id = row.get("id")
    return (url, issue_id) if isinstance(issue_id, int) else (url,)


def search(query: str, fetch: Fetch) -> list[dict]:
    found = []
    seen = set()
    total = None
    for page in range(1, 11):
        data = fetch(query, page)
        if data["incomplete_results"]:
            raise ReportError("GitHub returned an incomplete search. Retry later.")
        if total is None:
            total = data["total_count"]
            if total > 1000:
                raise ReportError(
                    "Over 1,000 matches. Narrow --since or skip open PRs with --merged-only."
                )
        if data["total_count"] != total:
            raise ReportError("Result count changed during pagination. Retry the report.")
        for row in data["items"]:
            keys = pr_keys(row)
            if not seen.isdisjoint(keys):
                raise ReportError("Search results overlap. Retry the report.")
            seen.update(keys)
            found.append(row)
        if len(found) == total:
            return found
        if len(data["items"]) < 100:
            break
    raise ReportError("Search pages overlapped or ended early. Retry the report.")


def closure_time(row: dict, start: datetime, end: datetime) -> str:
    """Verify the UTC timestamp before using it as a sort key and report date."""
    stamp = row.get("closed_at")
    try:
        closed = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError) as error:
        raise ReportError("GitHub returned an invalid closure date.") from error
    if not start <= closed <= end:
        raise ReportError("GitHub returned a closure outside the requested window.")
    return utc(closed)


def report(
    login: str,
    start: datetime,
    end: datetime,
    fetch: Fetch,
    *,
    exclude: tuple[str, ...] = (),
    merged_only: bool = False,
    include_closed: bool = False,
) -> dict:
    if start > end:
        raise ReportError("The start date must be in the past.")
    if merged_only and include_closed:
        raise ReportError("A merged-only report cannot include unmerged closures.")
    excluded = {name.lower() for name in (login, *exclude)}
    base = f"is:pr is:public author:{login}"
    window = f"{utc(start)}..{utc(end)}"
    seen = {}

    def external(section: str, query: str, date_key: str) -> list[dict]:
        records = []
        expected_state = "open" if section == "open" else "closed"
        for row in search(f"{base} {query}", fetch):
            repo = row["repository_url"].removeprefix("https://api.github.com/repos/")
            if repo.split("/")[0].lower() in excluded:
                continue
            merged_at = row["pull_request"]["merged_at"]
            if (section == "merged" and not merged_at) or (
                section != "merged" and merged_at is not None
            ):
                raise ReportError("GitHub returned inconsistent merge data. Retry the report.")
            if (section == "closed" or "state" in row) and row.get("state") != expected_state:
                raise ReportError("GitHub returned an inconsistent PR state. Retry the report.")
            for key in pr_keys(row):
                if key in seen:
                    raise ReportError(
                        f"A pull request appears as both {seen[key]} and {section}. "
                        "Retry the report."
                    )
                seen[key] = section
            record = {
                "repository": repo,
                "number": row["number"],
                "title": row["title"],
                "url": row["html_url"],
                "created_at": row["created_at"],
                "merged_at": merged_at,
            }
            if section == "closed":
                record["closed_at"] = closure_time(row, start, end)
            records.append(record)
        return sorted(records, key=lambda r: r[date_key], reverse=True)

    result = {
        "login": login,
        "since": utc(start),
        "until": utc(end),
        "excluded_owners": sorted(excluded),
        "merged": external("merged", f"is:merged merged:{window}", "merged_at"),
    }
    if not merged_only:
        result["open"] = external("open", "is:open", "created_at")
    if include_closed:
        # GitHub's is:unmerged also matches open PRs.
        result["closed_unmerged"] = external(
            "closed", f"is:closed is:unmerged closed:{window}", "closed_at"
        )
    return result


def summarize(data: dict) -> dict:
    """Group a complete report without fetching each pull request again."""
    durations = defaultdict(list)
    pending = defaultdict(list)
    for pr in data["merged"]:
        opened = datetime.fromisoformat(pr["created_at"].replace("Z", "+00:00"))
        merged = datetime.fromisoformat(pr["merged_at"].replace("Z", "+00:00"))
        if merged < opened:
            raise ReportError("GitHub returned a merge time before the pull request was opened.")
        durations[pr["repository"]].append((merged - opened).total_seconds())
    for pr in data.get("open", []):
        pending[pr["repository"]].append(pr)
    closed = Counter(pr["repository"] for pr in data.get("closed_unmerged", []))

    rows = []
    for name in sorted(durations.keys() | pending.keys() | closed.keys()):
        times = durations[name]
        row = {
            "repository": name,
            "merged": len(times),
            "median_merge_seconds": median(times) if times else None,
        }
        if "open" in data:
            oldest = min(
                pending[name], key=lambda pr: (pr["created_at"], pr["number"]), default=None
            )
            row.update(
                open=len(pending[name]),
                oldest_open_at=oldest["created_at"] if oldest else None,
                oldest_open_url=oldest["url"] if oldest else None,
            )
        if "closed_unmerged" in data:
            row["closed_unmerged"] = closed[name]
        rows.append(row)
    if "open" in data:
        rows.sort(key=lambda row: (row["oldest_open_at"] is None, row["oldest_open_at"]))
    meta = {k: v for k, v in data.items() if k not in ("merged", "open", "closed_unmerged")}
    if "closed_unmerged" in data:
        meta["include_closed"] = True
    return {**meta, "include_open": "open" in data, "repositories": rows}


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    minutes, seconds_left = divmod(int(seconds + 0.5), 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {seconds_left}s"
    return f"{seconds_left}s"


def summary_table(data: dict) -> list[str]:
    if not data["repositories"]:
        return ["None found."]
    header = ["Repository", "Merged", "Median time to merge"]
    if data["include_open"]:
        header += ["Open", "Oldest open (UTC)"]
    if data.get("include_closed"):
        header.append("Closed without merging")
    table = [header, ["---"] * len(header)]
    for row in data["repositories"]:
        cells = [row["repository"], str(row["merged"]), duration(row["median_merge_seconds"])]
        if data["include_open"]:
            date_opened = row["oldest_open_at"]
            link = f"[{date_opened[:10]}]({row['oldest_open_url']})" if date_opened else "—"
            cells += [str(row["open"]), link]
        if data.get("include_closed"):
            cells.append(str(row["closed_unmerged"]))
        table.append(cells)
    return ["| " + " | ".join(cells) + " |" for cells in table]


def escape(title: str) -> str:
    text = " ".join(title.split())
    text = "".join(c for c in text if c.isprintable())
    return re.sub(r"([\\\[\]_*~`|])", r"\\\1", html.escape(text)).replace("@", "&#64;")


def markdown(data: dict) -> str:
    show_closed = "closed_unmerged" in data or data.get("include_closed")
    window = "Merge and closure" if show_closed else "Merge"
    lines = [
        f"# Public pull requests by {data['login']}",
        "",
        f"{window} window: {data['since']} to {data['until']}",
        "",
        "Excluded owners: " + ", ".join(data["excluded_owners"]),
        "",
    ]
    if "repositories" in data:
        return "\n".join(lines + summary_table(data))
    merged = data["merged"]
    repos = {pr["repository"] for pr in merged}
    lines += [
        f"## Merged ({len(merged)} across {len(repos)} "
        f"{'repository' if len(repos) == 1 else 'repositories'})",
    ]
    for section in ("merged", "open", "closed_unmerged"):
        if section not in data:
            continue
        if section == "open":
            lines += ["", f"## Still open ({len(data[section])}, all dates)"]
        if section == "closed_unmerged":
            lines += ["", f"## Closed without merging ({len(data[section])})"]
        lines.append("")
        if not data[section]:
            lines.append("None found.")
        for pr in data[section]:
            day = (pr["merged_at"] or pr.get("closed_at") or pr["created_at"])[:10]
            ref = f"{pr['repository']}#{pr['number']}"
            lines.append(f"- {day} [{ref}]({pr['url']}) {escape(pr['title'])}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("login", type=owner)
    parser.add_argument(
        "--since",
        type=date.fromisoformat,
        metavar="YYYY-MM-DD",
        help="include merges and requested closures since midnight UTC (default: past 12 months)",
    )
    parser.add_argument(
        "--exclude-owner",
        action="append",
        type=owner,
        default=[],
        help="omit an additional owner or organization (repeatable)",
    )
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--merged-only", action="store_true", help="omit the open PR search")
    scope.add_argument(
        "--include-closed",
        action="store_true",
        help="also report PRs closed without merging during the window",
    )
    parser.add_argument(
        "--summary", action="store_true", help="show counts and median time to merge per repository"
    )
    parser.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    parser.add_argument("--gh", action="store_true", help="use your GitHub CLI session")
    args = parser.parse_args(argv)
    end = datetime.now(timezone.utc).replace(microsecond=0)
    start = year_ago(end)
    if args.since:
        start = datetime.combine(args.since, datetime.min.time(), timezone.utc)

    def fetch(query: str, page: int) -> dict:
        return github(query, page, use_gh=args.gh)

    try:
        data = report(
            args.login,
            start,
            end,
            fetch,
            exclude=args.exclude_owner,
            merged_only=args.merged_only,
            include_closed=args.include_closed,
        )
        if args.summary:
            data = summarize(data)
    except (ReportError, OSError, subprocess.TimeoutExpired, ValueError, KeyError) as error:
        print(f"merge-ledger: {error}", file=sys.stderr)
        return 1
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(data, indent=2) if args.json else markdown(data))
    return 0


if __name__ == "__main__":
    sys.exit(main())
