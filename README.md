# Merge Ledger

Turn a GitHub username into a linked record of public pull requests for a release
retrospective, portfolio or maintainer report. Merged changes and open reviews get
separate sections. Repositories under the author's own username are excluded.

## Install and run

Use Python 3.10 or later in a virtual environment. Install the
[0.2.0 release](https://github.com/jamalstingray/merge-ledger/releases/tag/v0.2.0)
and replace `octocat` with the GitHub username you want to look up.

```sh
python -m pip install https://github.com/jamalstingray/merge-ledger/releases/download/v0.2.0/merge_ledger-0.2.0-py3-none-any.whl
merge-ledger octocat
merge-ledger octocat --summary
merge-ledger octocat --since 2026-01-01 --exclude-owner my-org --merged-only
merge-ledger octocat --json > contributions.json
```

The default public search needs no credentials or third-party packages.
From a checkout, run `python merge_ledger.py octocat` directly or install
the command with `python -m pip install .`.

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

The command exits with status 1 and a diagnostic on stderr if a query fails,
returns incomplete pages or exceeds GitHub's 1,000-result search limit. Shorten
the window or omit open PRs if necessary. A successful report with no matches
exits with status 0. No reports are uploaded.

## Development

```sh
python -m pip install ".[dev]"
python -m pytest -q
ruff check .
ruff format --check .
```

Tests use synthetic search responses. Please include a minimal, anonymized
example when reporting a counting discrepancy.

MIT licensed. The initial implementation, documentation and tests were generated with
OpenAI Codex.
