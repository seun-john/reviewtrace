"""Regressions from the December 2026 review: short supervisor comments must be assessed."""

from __future__ import annotations

import pytest

from reviewtrace.analysis.classifier import classify, is_acknowledgement, looks_like_request
from reviewtrace.analysis.request_spec import parse_request
from reviewtrace.core import audit_word_comments
from reviewtrace.diff.table_diff import diff_tables
from reviewtrace.extractors.docx import load_document
from reviewtrace.models.diff import TableChangeKind
from reviewtrace.models.finding import Status as St
from reviewtrace.models.issue import IssueCategory as C
from tests.fixtures.docx_builder import Anchor, DocxBuilder
from tests.helpers import one

SENT = "The respondents was mostly young and has lived in the area for many year."
OTHER = "Data were collected between March and June using a structured questionnaire."
NEW_ELSEWHERE = "This added paragraph discusses something else entirely and is quite long."


def doc(*paras: str) -> DocxBuilder:
    b = DocxBuilder()
    b.heading("1 Introduction", 1)
    for p in paras:
        b.para(p)
    return b


class TestClassifier:
    @pytest.mark.parametrize(
        "text",
        [
            "Rewrite",
            "Recast",
            "Grammar",
            "Tense",
            "Paraphrase",
            "Rephrase",
            "Spelling",
            "Plagiarised",
            "??",
            "Align with objective",
        ],
    )
    def test_terse_language_requests_are_rewrites(self, text: str) -> None:
        r = classify(text)
        assert r.category is C.REWRITE
        assert r.actionable

    @pytest.mark.parametrize("text", ["Source?", "Ref?", "Reference?", "Cite"])
    def test_citation_queries(self, text: str) -> None:
        r = classify(text)
        cat = r.category
        assert cat is C.CITE

    @pytest.mark.parametrize("text", ["Spell out LGA", "Write in full"])
    def test_spell_out_is_a_correction(self, text: str) -> None:
        r = classify(text)
        cat = r.category
        assert cat is C.CORRECT

    def test_formatting_requests(self) -> None:
        for text in ("Italicise", "Table should be in APA format, no shading"):
            r = classify(text)
            cat = r.category
            assert cat is C.REFORMAT, text

    def test_expunge_is_remove(self) -> None:
        r = classify("Expunge")
        assert r.category is C.REMOVE

    def test_praise_is_acknowledgement(self) -> None:
        assert is_acknowledgement("Good")
        assert is_acknowledgement("Ok")
        assert not is_acknowledgement("Rewrite")

    def test_terse_notes_look_like_requests(self) -> None:
        for text in ("Tense", "Grammar", "Source?"):
            assert looks_like_request(text), text

    def test_computed_value_is_a_correction(self) -> None:
        spec = parse_request("Check this percentage; 215/410 is 52.4")
        assert spec.numeric_correction is not None
        assert spec.numeric_correction[1] == "52.4"


class TestRewriteAssessment:
    @pytest.mark.parametrize("comment", ["Rewrite", "Grammar", "Tense", "Recast"])
    def test_unchanged_anchor_is_unresolved(self, tmp_path, comment: str) -> None:
        f = one(tmp_path, doc(SENT, OTHER), doc(SENT, OTHER, NEW_ELSEWHERE), comment, anchor=SENT)
        assert f.status is St.UNRESOLVED

    def test_grammar_fixed_is_resolved(self, tmp_path) -> None:
        fixed = "The respondents were mostly young and had lived in the area for many years."
        f = one(tmp_path, doc(SENT, OTHER), doc(fixed, OTHER), "Grammar", anchor=SENT)
        assert f.status is St.RESOLVED

    def test_rewrite_with_one_word_changed_needs_review(self, tmp_path) -> None:
        light = SENT.replace("mostly", "largely")
        f = one(tmp_path, doc(SENT, OTHER), doc(light, OTHER), "Rewrite", anchor=SENT)
        assert f.status is St.NEEDS_REVIEW

    def test_full_rewrite_is_resolved(self, tmp_path) -> None:
        new = "Most respondents were young adults who had lived locally for several years."
        f = one(tmp_path, doc(SENT, OTHER), doc(new, OTHER), "Rewrite", anchor=SENT)
        assert f.status is St.RESOLVED


class TestSpellOut:
    BEFORE = "The survey covered every LGA in the state over two years."

    def test_unchanged(self, tmp_path) -> None:
        f = one(
            tmp_path,
            doc(self.BEFORE, OTHER),
            doc(self.BEFORE, OTHER),
            "Spell out LGA",
            anchor=self.BEFORE,
        )
        assert f.status is St.UNRESOLVED

    def test_spelled_out(self, tmp_path) -> None:
        after = self.BEFORE.replace("LGA", "Local Government Area (LGA)")
        f = one(
            tmp_path,
            doc(self.BEFORE, OTHER),
            doc(after, OTHER),
            "Spell out LGA",
            anchor=self.BEFORE,
        )
        assert f.status is St.RESOLVED


class TestCiteInPlace:
    CLAIM = "Malaria remains the leading cause of hospital admission among children."

    def test_unchanged_claim_is_unresolved(self, tmp_path) -> None:
        f = one(
            tmp_path,
            doc(self.CLAIM, OTHER),
            doc(self.CLAIM, OTHER, NEW_ELSEWHERE),
            "Source?",
            anchor=self.CLAIM,
        )
        assert f.status is St.UNRESOLVED

    def test_author_date_added(self, tmp_path) -> None:
        cited = self.CLAIM[:-1] + " (Okafor, 2019)."
        f = one(tmp_path, doc(self.CLAIM, OTHER), doc(cited, OTHER), "Ref?", anchor=self.CLAIM)
        assert f.status is St.RESOLVED

    def test_bracket_number_added(self, tmp_path) -> None:
        cited = self.CLAIM[:-1] + " [4]."
        f = one(tmp_path, doc(self.CLAIM, OTHER), doc(cited, OTHER), "Cite", anchor=self.CLAIM)
        assert f.status is St.RESOLVED

    def test_superscript_added(self, tmp_path) -> None:
        o = doc(self.CLAIM, OTHER)
        r = DocxBuilder()
        r.heading("1 Introduction", 1)
        r.raw(
            '<w:p><w:r><w:t xml:space="preserve">' + self.CLAIM + "</w:t></w:r>"
            '<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t>12</w:t></w:r></w:p>'
        )
        r.para(OTHER)
        f = one(tmp_path, o, r, "Source?", anchor=self.CLAIM)
        assert f.status is St.RESOLVED

    def test_edit_without_citation_is_unresolved(self, tmp_path) -> None:
        edited = self.CLAIM.replace("leading", "main")
        f = one(tmp_path, doc(self.CLAIM, OTHER), doc(edited, OTHER), "Source?", anchor=self.CLAIM)
        assert f.status is St.UNRESOLVED


class TestUnclearComments:
    def test_unclear_comment_on_untouched_text_is_reported(self, tmp_path) -> None:
        f = one(tmp_path, doc(SENT, OTHER), doc(SENT, OTHER), "Hmm, this part", anchor=SENT)
        assert f.status is St.UNRESOLVED

    def test_praise_is_not_reported(self, tmp_path) -> None:
        f = one(tmp_path, doc(SENT, OTHER), doc(SENT, OTHER), "Good", anchor=SENT)
        assert f.status is not St.UNRESOLVED


class TestTables:
    def test_formatting_comment_on_table_is_not_assessable(self, tmp_path) -> None:
        rows = [["Age", "n", "%"], ["18-24", "40", "20"], ["25-34", "60", "30"]]
        o = doc(OTHER).table(rows)
        r = doc(OTHER).table([["Age", "n", "%"], ["18-24", "41", "20"], ["25-34", "60", "30"]])
        f = one(tmp_path, o, r, "Table should be in APA format, no shading", anchor="18-24")
        assert f.status is St.NOT_ASSESSABLE

    def test_rewritten_table_is_paired_not_added_and_removed(self, tmp_path) -> None:
        o = doc(OTHER).table(
            [["Variable", "n", "%"], ["Male", "40", "20"], ["Female", "160", "80"]]
        )
        r = doc(OTHER).table(
            [
                ["Characteristic", "Frequency", "Percent"],
                ["Male", "41", "20.5"],
                ["Female", "159", "79.5"],
            ]
        )
        changes = diff_tables(
            load_document(o.save(tmp_path / "o.docx"), comments=False),
            load_document(r.save(tmp_path / "r.docx"), comments=False),
        )
        kinds = [c.kind for c in changes]
        assert kinds == [TableChangeKind.MODIFIED]

    def test_small_uncaptioned_table_value_fix_is_verified(self, tmp_path) -> None:
        def table(male: str, female: str, comment: bool) -> DocxBuilder:
            b = DocxBuilder().heading("4 Results", 1).para("Prevalence by sex is shown below.")
            b.table([["Male", [Anchor(1, male)] if comment else male], ["Female", female]])
            if comment:
                b.comment(1, "This should be 52.4")
            return b

        report = audit_word_comments(
            table("54.2", "45.8", True).save(tmp_path / "o.docx"),
            table("52.4", "47.6", False).save(tmp_path / "r.docx"),
        )
        assert report.findings[0].status is St.RESOLVED


def test_show_the_formula_is_a_request() -> None:
    r = classify("Show the formula and how you arrived at this figure")
    assert r.category is C.ADD
    assert r.actionable


def test_praise_is_left_out_of_coverage() -> None:
    from reviewtrace.models.finding import Confidence, Finding
    from reviewtrace.models.issue import IssueSource, ReviewIssue
    from reviewtrace.models.report import AuditMode, AuditReport

    issues = [
        ReviewIssue(
            id="RT-001", source=IssueSource.ISSUES_FILE, comment_text="Good", actionable=False
        ),
        ReviewIssue(
            id="RT-002", source=IssueSource.ISSUES_FILE, comment_text="Explain", category=C.EXPLAIN
        ),
    ]
    findings = [
        Finding(
            issue_id=i.id,
            status=St.NOT_ASSESSABLE,
            confidence=Confidence.LOW,
            rationale="r",
            evidence=[],
        )
        for i in issues
    ]
    block = AuditReport(mode=AuditMode.ISSUES_FILE, issues=issues, findings=findings).coverage
    assert (block["items"], block["undecided"], block["suppressed"]) == (1, 1, 1)
