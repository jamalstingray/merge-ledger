"""Report merged and open pull requests outside a GitHub user's own repositories."""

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
from collections.abc import Callable
from datetime import date, datetime, timezone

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
        if error.code in (403, 429):
            raise ReportError("GitHub denied the request. Retry later or use --gh.") from error
        raise


def search(query: str, fetch: Fetch) -> list[dict]:
    found = {}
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
            found[row["html_url"]] = row
        if len(found) == total:
            return list(found.values())
        if len(data["items"]) < 100:
            break
    raise ReportError("Search pages overlapped or ended early. Retry the report.")


def report(
    login: str,
    start: datetime,
    end: datetime,
    fetch: Fetch,
    *,
    exclude: tuple[str, ...] = (),
    merged_only: bool = False,
) -> dict:
    if start > end:
        raise ReportError("The start date must be in the past.")
    excluded = {name.lower() for name in (login, *exclude)}
    base = f"is:pr is:public author:{login}"
    merged = search(f"{base} is:merged merged:{utc(start)}..{utc(end)}", fetch)
    active = [] if merged_only else search(f"{base} is:open", fetch)

    def external(rows: list[dict], *, is_merged: bool) -> list[dict]:
        records = []
        for row in rows:
            repo = row["repository_url"].removeprefix("https://api.github.com/repos/")
            if repo.split("/")[0].lower() in excluded:
                continue
            merged_at = row["pull_request"]["merged_at"]
            if bool(merged_at) != is_merged:
                raise ReportError("GitHub returned inconsistent merge data. Retry the report.")
            records.append(
                {
                    "repository": repo,
                    "number": row["number"],
                    "title": row["title"],
                    "url": row["html_url"],
                    "created_at": row["created_at"],
                    "merged_at": merged_at,
                }
            )
        return sorted(records, key=lambda r: r["merged_at"] or r["created_at"], reverse=True)

    result = {
        "login": login,
        "since": utc(start),
        "until": utc(end),
        "excluded_owners": sorted(excluded),
        "merged": external(merged, is_merged=True),
    }
    if not merged_only:
        result["open"] = external(active, is_merged=False)
    return result


def escape(title: str) -> str:
    text = " ".join(title.split())
    text = "".join(c for c in text if c.isprintable())
    return re.sub(r"([\\\[\]_*~`|])", r"\\\1", html.escape(text)).replace("@", "&#64;")


def markdown(data: dict) -> str:
    merged = data["merged"]
    repos = {pr["repository"] for pr in merged}
    lines = [
        f"# Public pull requests by {data['login']}",
        "",
        f"Merge window: {data['since']} to {data['until']}",
        "",
        "Excluded owners: " + ", ".join(data["excluded_owners"]),
        "",
        f"## Merged ({len(merged)} across {len(repos)} "
        f"{'repository' if len(repos) == 1 else 'repositories'})",
    ]
    for section in ("merged", "open"):
        if section not in data:
            continue
        if section == "open":
            lines += ["", f"## Still open ({len(data[section])}, all dates)"]
        lines.append("")
        if not data[section]:
            lines.append("None found.")
        for pr in data[section]:
            day = (pr["merged_at"] or pr["created_at"])[:10]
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
        help="include merges since midnight UTC (default: past 12 months)",
    )
    parser.add_argument(
        "--exclude-owner",
        action="append",
        type=owner,
        default=[],
        help="omit an additional owner or organization (repeatable)",
    )
    parser.add_argument("--merged-only", action="store_true", help="omit the open PR search")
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
            args.login, start, end, fetch, exclude=args.exclude_owner, merged_only=args.merged_only
        )
    except (ReportError, OSError, subprocess.TimeoutExpired, ValueError, KeyError) as error:
        print(f"merge-ledger: {error}", file=sys.stderr)
        return 1
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(data, indent=2) if args.json else markdown(data))
    return 0


if __name__ == "__main__":
    sys.exit(main())
