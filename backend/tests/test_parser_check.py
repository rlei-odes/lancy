"""Parser upgrade check (lancy.parser_check), offline: a small Markdown
corpus snapshotted, changed, snapshotted again."""

from pathlib import Path

from lancy import parser_check
from lancy.config import settings


def _corpus(root: Path, second_section: str) -> None:
    (root / "a").mkdir(parents=True, exist_ok=True)
    (root / "a" / "pa-12.md").write_text(
        "# Prüfanweisung PA-12\n\n## Zweck\n\nSichtprüfung aller Gehäuse.\n\n"
        f"## Grenzwerte\n\n{second_section}\n", encoding="utf-8")
    (root / "a" / "log.txt").write_text("Ölwechsel durchgeführt, 4,5 l.\n", encoding="utf-8")
    (root / "a" / "broken.pdf").write_bytes(b"not a pdf")


def test_a_snapshot_keeps_hashes_and_a_diff_names_what_changed(monkeypatch, tmp_path):
    monkeypatch.setenv("PARSE_CACHE_DIR", str(tmp_path / "cache"))
    settings.cache_clear()
    corpus = tmp_path / "corpus"
    try:
        _corpus(corpus, "Kratzer bis 0,5 mm.")
        before = parser_check.snapshot(corpus, None)
        _corpus(corpus, "Kratzer bis 0,3 mm; Dellen nicht zulässig.")
        sample = tmp_path / "sample.txt"
        sample.write_text("# the sample\na/pa-12.md\n\na/log.txt\na/broken.pdf\n")
        after = parser_check.snapshot(corpus, sample)
    finally:
        settings.cache_clear()

    assert set(before["documents"]) == {"a/pa-12.md", "a/log.txt", "a/broken.pdf"}
    assert "error" in before["documents"]["a/broken.pdf"]
    pa = before["documents"]["a/pa-12.md"]
    # Hashes and counts only, no text.
    assert "Sichtprüfung" not in str(before) and len(pa["chunks"]) == len(pa["tokens"]) > 0

    d = parser_check.diff(before, after)
    assert d["unchanged"] == 2 and list(d["changed"]) == ["a/pa-12.md"]
    c = d["changed"]["a/pa-12.md"]
    assert c["removed"] == c["added"] == 1 and c["kept"] == len(pa["chunks"]) - 1
    summary = parser_check._summary(d)
    assert "2 documents unchanged, 1 changed" in summary and "a/pa-12.md: chunks" in summary
