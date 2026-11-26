import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import patch

from manga_translator.utils.concurrent_pipeline import ConcurrentPipeline


def test_qt_runtime_is_initialized_before_pipeline_workers():
    pipeline = ConcurrentPipeline(SimpleNamespace(_check_cancelled=lambda: None))
    events = []
    caller = threading.get_ident()

    def initialize():
        events.append(('initialize', threading.get_ident()))

    def worker(*args):
        assert events[0] == ('initialize', caller)
        assert threading.get_ident() != caller
        events.append(('worker', threading.get_ident()))

    with patch('manga_translator.rendering.text_render._ensure_qt_runtime', initialize), \
         patch.object(pipeline, '_detection_ocr_thread', worker), \
         patch.object(pipeline, '_translation_thread', worker), \
         patch.object(pipeline, '_inpaint_thread', worker), \
         patch.object(pipeline, '_render_thread', worker):
        asyncio.run(pipeline.process_batch(['page.png'], [None]))
    assert len(events) == 5
