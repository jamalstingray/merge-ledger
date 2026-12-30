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
