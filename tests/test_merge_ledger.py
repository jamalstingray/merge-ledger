import json
from datetime import datetime, timezone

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


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(None, "—"), (0, "0s"), (59.5, "1m 0s"), (3900, "1h 5m"), (90000, "1d 1h")],
)
def test_duration(seconds, expected):
    assert ledger.duration(seconds) == expected
