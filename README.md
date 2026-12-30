# Merge Ledger

Turn a GitHub username into a linked record of public pull requests for a release
retrospective, portfolio or maintainer report. The default report separates merged
changes from open reviews. Add `--include-closed` to see what closed without a merge.
Repositories under the author's own username are excluded.

## Install and run

Use Python 3.10 or later in a virtual environment. Run this from a checkout
and replace `octocat` with the GitHub username you want to look up.

```sh
python -m pip install .
merge-ledger octocat
merge-ledger octocat --summary
merge-ledger octocat --since 2026-01-01 --exclude-owner my-org --merged-only
merge-ledger octocat --json > contributions.json
```

The default public search needs no credentials or third-party packages.
You can also run `python merge_ledger.py octocat` directly or install a wheel
from [GitHub releases](https://github.com/jamalstingray/merge-ledger/releases).
The optional closure report requires version 0.3.0 or later.

## Example output

Illustrative data for a developer with one merged change and an open review:

```md
# Public pull requests by alex

Merge window: 2025-12-01T12:00:00Z to 2026-12-01T12:00:00Z

Excluded owners: alex

## Merged (1 across 1 repository)

- 2026-09-11 [team/tool#42](https://github.com/team/tool/pull/42) Fix empty output

## Still open (1, all dates)

- 2026-11-28 [team/tool#67](https://github.com/team/tool/pull/67) Test path handling
```

## Review a repository at a time

Run `merge-ledger octocat --summary` to see which pull requests have been open
the longest. Each date links to the oldest open PR in that repository.

| Repository | Merged | Median time to merge | Open | Oldest open (UTC) |
| --- | --- | --- | --- | --- |
| team/tool | 1 | 2d 3h | 1 | 2026-11-28 |
| team/library | 0 | — | 1 | 2026-11-30 |

These example numbers describe one author's contributions. The median measures
elapsed time from opening to merging for that author's merged PRs in the window.
It includes time spent in draft and waiting for changes. It cannot predict how
quickly maintainers will respond. A dash means no data.

Add `--merged-only` to omit the two open columns. With `--summary --json`, the
`repositories` array includes counts, `median_merge_seconds` and, when requested,
`oldest_open_at` and `oldest_open_url`. Missing durations and dates are null.
The summary uses the same queries as a detailed report.

## Find work that closed without merging

When a PR disappears from the open list, check how it ended.

```sh
merge-ledger octocat --since 2026-01-01 --include-closed
merge-ledger octocat --include-closed --summary --json
```

`--include-closed` adds a search for PRs that are still closed and were never
merged. The extra section is sorted by closure date, newest first. The same
UTC window applies to merges and closures. A reopened PR appears only in the open
list. GitHub search reports current state, so this cannot reconstruct earlier
close and reopen events or explain why a maintainer closed a PR.

Detailed JSON adds a `closed_unmerged` array with `closed_at` on each entry.
The summary adds a `closed_unmerged` count per repository, including repositories
with only closures. These PRs have no effect on median time to merge.
Omit the flag for the original output and query count. The flag cannot be combined
with `--merged-only`.

## What counts

- The default window runs from the same UTC time one calendar year ago through
  the start of the report. February 29 maps to February 28 in the previous year.
  `--since YYYY-MM-DD` starts at midnight UTC on the selected date.
- Merged PRs are filtered and sorted by **merge date**. A PR opened years earlier
  can appear if it was merged recently. Open PRs show their creation dates and
  are listed regardless of age. Use `--merged-only` to skip this query.
- GitHub account names are compared case-insensitively. Add `--exclude-owner` for
  each organization or other account you control. GitHub search cannot infer your
  role in a project. The tool does not evaluate contribution quality or program eligibility.
- Without `--summary`, `--json` returns the window, excluded owners and arrays of pull requests with their
  original titles, dates, repository names, numbers and links.

## Reliability and privacy

Only public pull requests on github.com are queried. Searches are read-only and
can lag behind recent activity. For higher rate limits, pass `--gh` to use an
existing GitHub CLI login. This mode also requests only public results.
If GitHub rate-limits a search, wait for the limit to reset. Merge Ledger
stops on the first failed request and leaves stdout empty.

The command exits with status 1 and a diagnostic on stderr if a query fails,
returns incomplete pages or exceeds GitHub's 1,000-result search limit. If a PR
appears twice across pages or states, the command stops before printing a
partial report. It checks both the URL and GitHub's issue ID so a repository
rename cannot hide a duplicate when the ID is available.
For a search that exceeds the limit, shorten the window or omit
open PRs. A successful report with no matches exits with status 0. No reports
are uploaded.

## Development

```sh
python -m pip install ".[dev]"
python -m pytest -q
ruff check .
ruff format --check .
```

Tests use synthetic search responses. Please include a minimal, anonymized
example when reporting a counting discrepancy.

MIT licensed. OpenAI Codex generated the initial implementation, documentation
and tests and added the optional closure report.
