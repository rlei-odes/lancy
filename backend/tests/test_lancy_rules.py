"""Lancy's own rules on top of the components: quote matching, the table
reader's reconciliation, revision order, intake metadata, character clean-up."""

from collections import Counter

import pytest

from lancy import intake, parsing
from lancy.answer import quote_found
from lancy.tables import _max_tokens, _reconcile


def test_quote_found_ignores_punctuation_and_folds_sharp_s():
    # A table row's "|" written as ":", and Swiss spelling inside a quote.
    assert quote_found("Auslöser: 8D-2026-007", "| Auslöser | 8D-2026-007 |")
    assert quote_found("gemäss ECN-2026-014", "gemäß ECN-2026-014")
    # Words and numbers must be the source's.
    assert not quote_found("4,6 l", "4,5 l synthetisches Öl")
    assert not quote_found("", "anything")


@pytest.mark.parametrize(
    ("vlm", "expected"),
    [
        ("undSichtprüfung", "und Sichtprüfung"),  # joined at a line wrap
        ("gemäß ECN", "gemäss ECN"),  # Swiss spelling from the text layer
        ("Messerrehzahl", "Messerdrehzahl"),  # a dropped letter
        ("lassen,Lüftungsschlütze", "lassen, Lüftungsschlitze"),  # joined and misread
        ("Schrauben2001-1182", "Schrauben 2001-1182"),
        ("160'000", "160'000"),  # numbers are never replaced by similar words
    ],
)
def test_reconcile_takes_words_from_the_text_layer(vlm, expected):
    layer = {"und", "Sichtprüfung", "gemäss", "ECN", "Messerdrehzahl", "lassen,", "Lüftungsschlitze",
             "Schrauben", "2001-1182", "160Ô000"}
    assert _reconcile(vlm, layer)[0] == expected


def test_output_limit_follows_the_text_layer():
    assert _max_tokens([]) == 8192  # a scan: no text layer
    assert _max_tokens(["word"]) == 528
    assert _max_tokens(["w"] * 2000) == 8192


def test_revision_order_is_natural():
    labels = ["10", "9", "B", "C", "A", "1.10", "1.9"]
    assert sorted(labels, key=intake.order_key) == ["1.9", "1.10", "9", "10", "A", "B", "C"]


def test_metadata_split_keeps_unknown_fields_in_extra():
    fixed, extra, related = intake.split_metadata(
        {"title": "T", "document_type": "Specification", "department": "QM", "related": ["ECN-1"]}
    )
    assert fixed == {"title": "T", "document_type": "Specification"}
    assert extra == {"department": "QM"}
    assert related == ["ECN-1"]
    with pytest.raises(ValueError):
        intake.split_metadata({"related": "ECN-1"})


def test_by_query_failures_raise():
    """A chunk left out of a flag update or delete is an error, not a count."""
    assert intake._checked("x", {"deleted": 2, "failures": []})["deleted"] == 2
    failure = {"id": "c1", "cause": {"type": "mapper_parsing_exception", "reason": "failed to parse field [embedding]"}}
    with pytest.raises(RuntimeError, match="1 documents failed, first: mapper_parsing_exception"):
        intake._checked("x", {"updated": 0, "failures": [failure]})
    with pytest.raises(RuntimeError, match="timed out"):
        intake._checked("x", {"timed_out": True, "failures": []})


def test_doc_path_is_unique_per_version_and_ends_in_the_file_name():
    a = intake.doc_path("SPEC-1", "C", "1", "Spec_RevC.pdf")
    b = intake.doc_path("SPEC-1", "C", "2", "Spec_RevC.pdf")
    assert a != b and a.endswith("Spec_RevC.pdf")
    assert parsing.doc_title(a) == "Spec RevC"
    assert "/" not in intake.doc_path("A/B", "C", "1", "x.pdf").split("/")[0]


def test_character_clean_up():
    counts = Counter()
    text = parsing._clean_text("gëmäss\x00 a\tb\x07  �", counts)
    assert text == "gëmäss a\tb  �"
    assert counts == Counter(nfc_changed=1, controls_removed=2, private_use=1, replacement_chars=1)


class _CaptureLlm:
    """Stands in for the generator: keeps the messages, answers one claim citing S1."""

    def __init__(self):
        self.messages = None

    async def run_async(self, messages, generation_kwargs):
        from haystack.dataclasses import ChatMessage

        self.messages = messages
        reply = '{"status": "answered", "claims": [{"text": "t", "citations": [{"source": "S1", "quote": "x"}]}], "missing": ""}'
        return {"replies": [ChatMessage.from_assistant(reply, meta={"finish_reason": "stop"})]}


def test_superseded_sources_are_marked_only_when_present():
    import asyncio

    from haystack import Document

    from lancy import answer

    current = Document(content="x 250 h", meta={"doc_title": "Spec RevC", "revision": "C"})
    old = Document(content="x 500 h", meta={"doc_title": "Spec RevB", "revision": "B", "superseded": True})
    llm = _CaptureLlm()
    asyncio.run(answer.answer(llm, "Welches Intervall?", [current]))
    plain = llm.messages[1].text
    assert answer.SUPERSEDED_NOTE not in plain and "status=" not in plain and "revision=" not in plain
    asyncio.run(answer.answer(llm, "Welches Intervall?", [current, old]))
    marked = llm.messages[1].text
    assert marked.endswith(answer.SUPERSEDED_NOTE)
    assert '<source id="S2" document="Spec RevB" revision="B" status="superseded">' in marked
    assert '<source id="S1" document="Spec RevC">' in marked
