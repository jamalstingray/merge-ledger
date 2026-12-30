# Merge Ledger

Turn a GitHub username into a linked record of public pull requests for a release
retrospective, portfolio or maintainer report. Merged changes and open reviews get
separate sections. Repositories under the author's own username are excluded.

```sh
python merge_ledger.py octocat
python merge_ledger.py octocat --since 2026-01-01 --exclude-owner my-org --merged-only
python merge_ledger.py octocat --json > contributions.json
```

Requires Python 3.10 or later. No runtime packages, credentials or setup are needed
for the default public search. To install the `merge-ledger` command, run
`python -m pip install .` from this checkout.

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
- `--json` returns the window, excluded owners and arrays of pull requests with their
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
