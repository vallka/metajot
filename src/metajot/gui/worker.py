from pathlib import Path
from typing import Optional

from PySide6.QtCore import QThread, Signal

from metajot.ai import AIResponse, generate_metadata
from metajot.metadata import ImageMetadata, read_metadata
from metajot.usage import TokenUsage


class ProcessingWorker(QThread):
    """Runs AI metadata generation for a batch of images off the UI thread.
    stop() takes effect between photos - an in-flight AI request for the
    current photo is allowed to finish."""

    # Signals carry the caller's index for each job (e.g. its position in the
    # full photo list), not the position within this batch.
    image_started = Signal(int)
    # index, ImageMetadata, AIResponse, TokenUsage
    image_done = Signal(int, object, object, object)
    image_failed = Signal(int, str)
    finished_all = Signal()

    def __init__(self, jobs: list[tuple[int, Path, Optional[ImageMetadata], bool]]):
        """Each job is (index, path, context, editorial): context is the metadata to
        give the AI instead of what's in the file - e.g. unsaved edits made
        in the GUI - or None to read it from the file.
        editorial tells the AI whether brands may be named."""
        super().__init__()
        self.jobs = jobs
        self.stop_requested = False

    def stop(self) -> None:
        self.stop_requested = True

    def run(self) -> None:
        for index, path, context, editorial in self.jobs:
            if self.stop_requested:
                break
            self.image_started.emit(index)
            try:
                current_meta: ImageMetadata = context or read_metadata(path)
                ai_data: AIResponse
                usage: TokenUsage
                ai_data, usage = generate_metadata(
                    path, current_meta, editorial
                )
                self.image_done.emit(index, current_meta, ai_data, usage)
            except Exception as e:
                self.image_failed.emit(index, str(e))
        self.finished_all.emit()
