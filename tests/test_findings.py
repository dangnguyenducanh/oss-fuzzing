"""findings.py and novelty.py on synthetic data: the public table must never count a bug that lacks a regression test or a report, and
must never carry a component name; the novelty search must find a root cause by function name and ignore documents that do not hold every term."""
import novelty
import findings


def row(**kw):
    d = dict(id="x", **{"class": "oob-read"}, counts_toward_k="yes", verdict="new", upstream_status="unreported", regression="pass", report="r.md", note="")
    d.update({"class" if k == "cls" else k: v for k, v in kw.items()})
    return d


def test_new_memory_bug_with_test_and_report_counts():
    assert findings.status_of(row()) == "report drafted, not yet sent"


def test_new_bug_without_regression_or_report_is_incomplete_not_counted():
    assert findings.status_of(row(regression="fail")).startswith("incomplete")
    assert findings.status_of(row(report="")).startswith("incomplete")


def test_public_and_fixed_are_reproduced_not_counted():
    assert findings.status_of(row(verdict="already-public")) == "already public (reproduced, not counted)"
    assert findings.status_of(row(verdict="already-fixed")) == "fixed upstream (reproduced, not counted)"


def test_non_memory_classes_are_listed_under_their_own_reason():
    assert findings.status_of(row(cls="ub-non-memory", counts_toward_k="no", verdict="not-a-memory-bug")) == "not counted: undefined behaviour only"
    assert findings.status_of(row(cls="slow-or-hang", counts_toward_k="no", verdict="not-a-memory-bug")) == "not counted: slow input or hang"
    assert findings.status_of(row(cls="unbounded-allocation", counts_toward_k="no", verdict="not-a-memory-bug")) == "not counted: unbounded allocation"
    assert findings.status_of(row(cls="leak", counts_toward_k="no", verdict="not-a-memory-bug")) == "not counted: leak"


def test_summary_groups_by_class_and_status_and_has_no_other_columns():
    rows = [row(id="a"), row(id="b"), row(id="c", verdict="already-public")]
    assert findings.summarize(rows) == [("oob-read", 1, "already public (reproduced, not counted)"), ("oob-read", 2, "report drafted, not yet sent")]


DOCS = [("#1", "OPEN", "heap overflow in Foo::bar", "heap overflow in Foo::bar\nthe call Foo::bar reads past the end"),
        ("GHSA-1", "published", "other", "other\nBaz::qux only")]


def test_search_requires_every_term_and_reports_the_first_matching_line():
    assert [h[0] for h in novelty.search(DOCS, ["foo::bar"])] == ["#1"]
    assert novelty.search(DOCS, ["foo::bar", "qux"]) == []
    assert novelty.search(DOCS, ["Baz::qux"])[0][3] == "Baz::qux only"
