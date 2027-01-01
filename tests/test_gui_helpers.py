from pathlib import Path

from PySide6.QtWidgets import QApplication

from metajot.gui import worker
from metajot.gui.detail_dialog import DetailDialog, parse_keywords
from metajot.gui.row_state import RowState
from metajot.location import Location
from metajot.metadata import ImageMetadata


def test_parse_keywords_splits_dedupes_and_keeps_order():
    text = "Scotland, Fife,\nKirkcaldy, kirkcaldy , , Ravenscraig Castle"
    assert parse_keywords(text) == [
        "Scotland",
        "Fife",
        "Kirkcaldy",
        "Ravenscraig Castle",
    ]


def test_parse_keywords_empty():
    assert parse_keywords(" , \n ") == []


def test_worker_passes_editorial_flag_to_ai(monkeypatch):
    seen = []

    def fake_generate(path, meta, editorial):
        seen.append((path.name, editorial))
        return object(), object()

    monkeypatch.setattr(worker, "generate_metadata", fake_generate)
    jobs = [
        (0, Path("a.jpg"), ImageMetadata(), True),
        (1, Path("b.jpg"), ImageMetadata(), False),
    ]
    worker.ProcessingWorker(jobs).run()
    assert seen == [("a.jpg", True), ("b.jpg", False)]


def test_detail_dialog_counters_follow_shutterstock_limits(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    state = RowState(
        path=Path("missing.jpg"),
        current_meta=ImageMetadata(date_created="20250830"),
        description="x" * 2040,
        keywords=["a", "b"],
        location=Location(city="Edinburgh", country="UK"),
    )
    dialog = DetailDialog([state], 0)
    assert "at least 7" in dialog.keywords_count.text()
    assert dialog.description_count.text() == "2040 / 2048"
    # The dateline pushes it over the limit.
    dialog.editorial_check.setChecked(True)
    assert "too long for Shutterstock" in dialog.description_count.text()
    assert not dialog._content_changed()
    dialog.deleteLater()
    app.processEvents()
