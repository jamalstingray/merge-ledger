import json
import urllib.error
from datetime import datetime, timezone
from io import BytesIO

import pytest

import merge_ledger as ledger

END = datetime(2024, 2, 29, 12, 34, 56, tzinfo=timezone.utc)
START = ledger.year_ago(END)


def pr(number=1, repo="someone/project", merged="2024-01-03T00:00:00Z"):
    return {
        "repository_url": f"https://api.github.com/repos/{repo}",
        "html_url": f"https://github.com/{repo}/pull/{number}",
        "title": f"Change {number}",
        "number": number,
        "created_at": "2022-05-01T00:00:00Z",
        "pull_request": {"merged_at": merged},
    }


def page(*items, total=None, incomplete=False):
    return {
        "total_count": len(items) if total is None else total,
        "incomplete_results": incomplete,
        "items": list(items),
    }


def test_window_uses_merge_time_and_filters_owners_case_insensitively():
    def fetch(query, number):
        assert query.startswith("is:pr is:public author:User ")
        assert number == 1
        if "is:open" in query:
            assert "merged:" not in query
            return page(pr(4, merged=None), pr(5, "user/own", None))
        assert query.endswith("is:merged merged:2023-02-28T12:34:56Z..2024-02-29T12:34:56Z")
        return page(pr(), pr(2, "USER/own"), pr(3, "Org/repo"))

    data = ledger.report("User", START, END, fetch, exclude=("org",))
    assert [row["number"] for row in data["merged"]] == [1]
    assert [row["number"] for row in data["open"]] == [4]
    md = ledger.markdown(data)
    assert "Merged (1 across 1 repository)" in md
    assert "2024-01-03 [someone/project#1]" in md
    assert "2022-05-01 [someone/project#4]" in md


def test_pagination_and_order():
    def fetch(query, number):
        assert "is:merged" in query
        if number == 1:
            return page(*(pr(i) for i in range(1, 101)), total=101)
        assert number == 2
        return page(pr(101, merged="2024-02-01T12:00:00Z"), total=101)

    data = ledger.report("User", START, END, fetch, merged_only=True)
    assert len(data["merged"]) == 101
    assert data["merged"][0]["number"] == 101
    assert "open" not in data
    assert "Still open" not in ledger.markdown(data)


@pytest.mark.parametrize(
    "response",
    [
        page(incomplete=True),
        page(total=1001),
        page(total=10),
        page(pr(), pr(), total=2),
        page(pr(5, merged=None)),
    ],
)
def test_incomplete_or_inconsistent_results_fail(response):
    with pytest.raises(ledger.ReportError):
        ledger.report("User", START, END, lambda *_: response, merged_only=True)


def test_pagination_detects_count_changes():
    first = page(*(pr(i) for i in range(1, 101)), total=101)
    with pytest.raises(ledger.ReportError, match="changed"):
        ledger.search("q", lambda _, n: first if n == 1 else page(pr(101), total=102))


def test_markdown_preserves_text_without_embedding_links_or_mentions():
    row = pr()
    row["title"] = "Fix [link](https://example.org)\n@team <script> **important**"
    data = ledger.report("User", START, END, lambda *_: page(row), merged_only=True)
    md = ledger.markdown(data)
    assert r"\[link\]" in md
    assert "@team" not in md
    assert "<script>" not in md
    assert data["merged"][0]["title"] == row["title"]


def test_cli_no_partial_stdout_on_failure(monkeypatch, capsys):
    monkeypatch.setattr(ledger, "github", lambda *a, **k: page(incomplete=True))
    assert ledger.main(["user", "--json"]) == 1
    output = capsys.readouterr()
    assert "incomplete" in output.err
    assert output.out == ""


def test_cli_rejects_search_qualifiers():
    with pytest.raises(SystemExit) as exc:
        ledger.main(["alice is:private"])
    assert exc.value.code == 2


def test_empty_result_is_distinct_from_error(monkeypatch, capsys):
    monkeypatch.setattr(ledger, "github", lambda *a, **k: page())
    assert ledger.main(["user", "--since", "2024-01-01"]) == 0
    out = capsys.readouterr().out
    assert "2024-01-01T00:00:00Z" in out
    assert out.count("None found.") == 2


def test_summary_orders_pending_work_and_measures_only_merged_prs():
    merged = [
        {**pr(i, "team/a", f"2024-01-03T00:0{i}:00Z"), "created_at": "2024-01-02T23:59:00Z"}
        for i in (1, 2)
    ]
    opened = [
        {**pr(4, "team/a", None), "created_at": "2024-02-10T00:00:00Z"},
        pr(5, "team/b", None),
        {**pr(6, "team/b", None), "created_at": "2024-02-20T00:00:00Z"},
        pr(7, "User/own", None),
    ]
    data = ledger.report(
        "User", START, END, lambda q, _: page(*opened) if "is:open" in q else page(*merged)
    )
    summary = ledger.summarize(data)
    oldest, newest = summary["repositories"]
    assert oldest == {
        "repository": "team/b",
        "merged": 0,
        "median_merge_seconds": None,
        "open": 2,
        "oldest_open_at": "2022-05-01T00:00:00Z",
        "oldest_open_url": "https://github.com/team/b/pull/5",
    }
    assert newest["median_merge_seconds"] == 150
    assert newest["merged"] == 2
    assert newest["open"] == 1
    assert summary["since"] == data["since"]
    assert "merged" not in summary and "open" not in summary
    assert len(data["open"]) == 3
    md = ledger.markdown(summary)
    assert "[2022-05-01](https://github.com/team/b/pull/5)" in md
    assert "team/a | 2 | 2m 30s | 1 |" in md


def test_summary_merged_only_omits_open_fields_and_search(monkeypatch, capsys):
    def fetch(query, number, **kwargs):
        assert "is:merged" in query
        return page(pr())

    monkeypatch.setattr(ledger, "github", fetch)
    assert ledger.main(["user", "--summary", "--merged-only", "--since", "2023-01-01"]) == 0
    md = capsys.readouterr().out
    assert "someone/project" in md and "Open" not in md
    assert ledger.main(["user", "--summary", "--merged-only", "--json"]) == 0
    repo = json.loads(capsys.readouterr().out)["repositories"][0]
    assert "open" not in repo and "oldest_open_url" not in repo


def test_summary_empty_and_no_pending_reviews():
    data = ledger.report("user", START, END, lambda *_: page())
    assert "None found." in ledger.markdown(ledger.summarize(data))
    data = ledger.report("user", START, END, lambda q, _: page() if "is:open" in q else page(pr()))
    row = ledger.summarize(data)["repositories"][0]
    assert row["open"] == 0
    assert row["oldest_open_at"] is None and row["oldest_open_url"] is None


def test_search_snapshots_cannot_count_a_pr_twice():
    with pytest.raises(ledger.ReportError, match="both merged and open"):
        ledger.report(
            "user", START, END, lambda q, _: page(pr(merged=None) if "is:open" in q else pr())
        )


def test_summary_rejects_negative_time_to_merge():
    row = {**pr(), "created_at": "2024-01-04T00:00:00Z"}
    report = ledger.report("user", START, END, lambda *_: page(row), merged_only=True)
    with pytest.raises(ledger.ReportError, match="before"):
        ledger.summarize(report)


def closed(number, repo="someone/project", when="2024-01-02T00:00:00Z"):
    return {**pr(number, repo, None), "state": "closed", "closed_at": when}


def test_closed_without_merge_is_opt_in_and_sorted_by_closure():
    searches = []

    def fetch(query, number):
        searches.append(query)
        assert number == 1
        if "is:merged" in query:
            return page(pr())
        if "is:open" in query:
            return page({**pr(2, merged=None), "state": "open", "closed_at": None})
        assert query == (
            "is:pr is:public author:User is:closed is:unmerged "
            "closed:2023-02-28T12:34:56Z..2024-02-29T12:34:56Z"
        )
        return page(
            closed(3, when=ledger.utc(START)),
            closed(4, when=ledger.utc(END)),
            closed(5, "USER/own"),
            closed(6, "Org/repo"),
        )

    default = ledger.report("User", START, END, fetch, exclude=("org",))
    assert len(searches) == 2
    searches.clear()
    data = ledger.report("User", START, END, fetch, exclude=("org",), include_closed=True)
    assert len(searches) == 3
    assert [row["number"] for row in data["closed_unmerged"]] == [4, 3]
    assert data["closed_unmerged"][0]["closed_at"] == ledger.utc(END)
    assert data["closed_unmerged"][0]["merged_at"] is None
    assert {k: v for k, v in data.items() if k != "closed_unmerged"} == default
    assert "closed_unmerged" not in default
    assert "include_closed" not in ledger.summarize(default)
    assert "Closed without merging" not in ledger.markdown(default)
    md = ledger.markdown(data)
    assert "Closed without merging (2)" in md
    assert "2024-02-29 [someone/project#4]" in md
    assert md.count("[someone/project#2]") == 1


def test_reopened_pr_is_only_open_even_when_it_was_previously_closed():
    reopened = {**closed(2), "state": "open", "closed_at": None}

    def fetch(query, number):
        return page(reopened) if "is:open" in query else page()

    data = ledger.report("user", START, END, fetch, include_closed=True)
    assert data["closed_unmerged"] == []
    assert "Closed without merging (0)" in ledger.markdown(data)
    row = ledger.summarize(data)["repositories"][0]
    assert row["open"] == 1 and row["closed_unmerged"] == row["merged"] == 0


def test_closed_summary_counts_repositories_with_no_other_activity(monkeypatch, capsys):
    def fetch(query, number, **kwargs):
        if "is:merged" in query:
            return page(pr())
        if "is:open" in query:
            return page(pr(2, "team/pending", None))
        return page(closed(3), closed(4, "team/done"))

    monkeypatch.setattr(ledger, "github", fetch)
    args = ["user", "--since", "2023-01-01", "--summary", "--include-closed"]
    assert ledger.main([*args, "--json"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert "closed_unmerged" not in summary
    pending, mixed, done = summary["repositories"]
    assert pending["open"] == 1 and pending["closed_unmerged"] == 0
    assert mixed["merged"] == 1 and mixed["closed_unmerged"] == 1
    assert done["closed_unmerged"] == 1 and done["open"] == done["merged"] == 0
    assert done["median_merge_seconds"] is None
    assert ledger.main(args) == 0
    md = capsys.readouterr().out
    assert "Closed without merging" in md
    assert "| team/done | 0 | — | 0 | — | 1 |" in md


@pytest.mark.parametrize(
    "bad_row",
    [
        {**closed(3), "state": "open"},
        {**closed(3), "pull_request": {"merged_at": ""}},
        {**closed(3), "pull_request": {"merged_at": "2024-01-02T00:00:00Z"}},
        closed(3, when=None),
        closed(3, when="2024-01-40T01:00:00Z"),
        closed(3, when="2024-02-29T12:34:57Z"),
        closed(3, when="2023-02-28T12:34:55Z"),
    ],
)
def test_closed_search_rejects_inconsistent_results(bad_row):
    def fetch(query, number):
        return page(bad_row) if "is:closed" in query else page()

    with pytest.raises(ledger.ReportError):
        ledger.report("user", START, END, fetch, include_closed=True)


def test_closure_requires_an_explicit_closed_state():
    item = closed(3)
    del item["state"]
    with pytest.raises(ledger.ReportError, match="state"):
        ledger.report(
            "user",
            START,
            END,
            lambda q, _: page(item) if "is:closed" in q else page(),
            include_closed=True,
        )


@pytest.mark.parametrize(
    ("opened", "ended"),
    [
        ({**pr(9, "team/old", None), "id": 71}, {**closed(9, "team/new"), "id": 71}),
        (pr(9, "team/project", None), closed(9, "Team/Project")),
        ({**pr(9, merged=None), "id": 71}, closed(9)),
    ],
)
def test_same_pr_across_searches_is_rejected_even_if_its_url_changes(opened, ended):
    def fetch(query, number):
        if "is:open" in query:
            return page(opened)
        return page(ended) if "is:closed" in query else page()

    with pytest.raises(ledger.ReportError, match="both open and closed"):
        ledger.report("user", START, END, fetch, include_closed=True)


def test_renamed_repo_cannot_disguise_overlapping_pages():
    first = page(*({**pr(i, "team/old"), "id": i + 100} for i in range(1, 101)), total=101)
    last = page({**pr(9, "team/new"), "id": 109}, total=101)
    with pytest.raises(ledger.ReportError, match="overlap"):
        ledger.search("q", lambda _, n: first if n == 1 else last)


def test_reopened_during_search_cannot_appear_in_two_sections(monkeypatch, capsys):
    def fetch(query, number, **kwargs):
        if "is:open" in query:
            return page(pr(2, merged=None))
        return page(closed(2)) if "is:closed" in query else page()

    monkeypatch.setattr(ledger, "github", fetch)
    assert ledger.main(["user", "--since", "2023-01-01", "--include-closed", "--json"]) == 1
    output = capsys.readouterr()
    assert not output.out
    assert "both open and closed" in output.err


def test_a_closed_pr_cannot_leak_into_the_open_list():
    def fetch(query, number):
        return page(closed(2)) if "is:open" in query else page()

    with pytest.raises(ledger.ReportError):
        ledger.report("user", START, END, fetch, include_closed=True)


def test_closed_search_failure_does_not_print_partial_report(monkeypatch, capsys):
    def fetch(query, number, **kwargs):
        if "is:closed" in query:
            return page(incomplete=True)
        return page(pr()) if "is:merged" in query else page()

    monkeypatch.setattr(ledger, "github", fetch)
    assert ledger.main(["user", "--include-closed"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "incomplete" in captured.err


@pytest.mark.parametrize(
    ("code", "reason", "headers"),
    [
        (403, "rate limit exceeded", {}),
        (403, "Forbidden", {"X-RateLimit-Remaining": "0"}),
        (403, "Forbidden", {"Retry-After": "60"}),
        (429, "Too Many Requests", {}),
    ],
)
def test_rate_limit_on_closure_search_stops_without_retry(
    monkeypatch, capsys, code, reason, headers
):
    attempts = []

    def respond(request, timeout):
        attempts.append(request.full_url)
        if "is%3Aclosed" in request.full_url:
            raise urllib.error.HTTPError(request.full_url, code, reason, headers, None)
        return BytesIO(json.dumps(page()).encode())

    monkeypatch.setattr(ledger.urllib.request, "urlopen", respond)
    assert ledger.main(["user", "--include-closed", "--json"]) == 1
    captured = capsys.readouterr()
    assert len(attempts) == 3 and not captured.out
    assert "rate limit" in captured.err.lower() and "--gh" not in captured.err


def test_contradictory_filters_fail_before_search(monkeypatch):
    monkeypatch.setattr(ledger, "github", lambda *a, **k: pytest.fail("unexpected request"))
    with pytest.raises(SystemExit) as exc:
        ledger.main(["user", "--merged-only", "--include-closed"])
    assert exc.value.code == 2


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(None, "—"), (0, "0s"), (59.5, "1m 0s"), (3900, "1h 5m"), (90000, "1d 1h")],
)
def test_duration(seconds, expected):
    assert ledger.duration(seconds) == expected
