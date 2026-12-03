import asyncio
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image

from manga_translator.utils.concurrent_pipeline import ConcurrentPipeline, PipelineAbortError


@pytest.mark.parametrize('reason', ['stop', 'cancel', 'critical'])
def test_stopped_enqueue_preserves_stop_reason(reason):
    def check_cancelled():
        if reason == 'cancel':
            raise asyncio.CancelledError

    pipeline = ConcurrentPipeline(SimpleNamespace(_check_cancelled=check_cancelled))
    pipeline.stop_workers = True
    if reason == 'critical':
        pipeline.has_critical_error = True
        pipeline.critical_error_msg = 'original failure'
    with pytest.raises(asyncio.CancelledError) as error:
        pipeline._enqueue_translation_task('page.png', None)
    assert isinstance(error.value, PipelineAbortError) == (reason != 'cancel')
    if reason == 'critical':
        assert str(error.value) == 'original failure'
    assert pipeline.translation_queue.empty()


def test_stop_during_merge_does_not_become_detection_failure(tmp_path, caplog):
    async def detection(config, ctx):
        return [object()], None, None

    async def ocr(config, ctx):
        return ctx.textlines

    async def merge(config, ctx):
        pipeline.stop_workers = True
        return [object()]

    translator = SimpleNamespace(
        _check_cancelled=lambda: None, verbose=False, save_quality=95,
        _run_detection=detection, _run_ocr=ocr, _run_textline_merge=merge,
        _save_editor_base_if_needed=lambda *args: None, ignore_errors=False,
    )
    pipeline = ConcurrentPipeline(translator)
    config = SimpleNamespace(colorizer=SimpleNamespace(colorizer=SimpleNamespace(value='none')),
                             upscale=SimpleNamespace(upscale_ratio=None))
    path = tmp_path / 'page.png'
    Image.new('RGB', (8, 8)).save(path)
    try:
        asyncio.run(pipeline._detection_ocr_async([str(path)], [config]))
        assert pipeline.detection_ocr_done
        assert not pipeline.has_critical_error
        assert pipeline.translation_queue.empty()
        assert pipeline.inpaint_queue.empty()
        assert not any(record.levelno >= 40 for record in caplog.records)
    finally:
        for ctx in pipeline.base_contexts.values():
            ctx.input.close()


@pytest.mark.parametrize('batch_size', [1, 3, 8])
def test_capacity_waits_for_render_completion(batch_size):
    pipeline = ConcurrentPipeline(SimpleNamespace(_check_cancelled=lambda: None), batch_size)
    limit = max(4, 2 * batch_size)
    pipeline.base_contexts = {str(i): object() for i in range(limit)}

    async def check():
        waiter = asyncio.create_task(pipeline._wait_for_pipeline_capacity())
        await asyncio.sleep(0.01)
        assert not waiter.done()
        with pipeline._lock:
            pipeline.base_contexts.pop('0')
        await asyncio.wait_for(waiter, 1)

    asyncio.run(check())


@pytest.mark.parametrize('cancel', [False, True])
def test_capacity_wait_is_interruptible(cancel):
    def check_cancelled():
        if cancel:
            raise asyncio.CancelledError

    pipeline = ConcurrentPipeline(SimpleNamespace(_check_cancelled=check_cancelled))
    pipeline.base_contexts = {str(i): object() for i in range(6)}

    async def check():
        waiter = asyncio.create_task(pipeline._wait_for_pipeline_capacity())
        if not cancel:
            await asyncio.sleep(0.01)
            pipeline.stop_workers = True
        with pytest.raises(asyncio.CancelledError if cancel else PipelineAbortError):
            await asyncio.wait_for(waiter, 1)

    asyncio.run(check())


def test_detection_waits_before_loading_and_all_pages_finish(tmp_path):
    loaded = []

    async def detection(config, ctx):
        loaded.append(len(pipeline.base_contexts) + 1)
        return [], None, None

    async def ocr(config, ctx):
        return []

    async def progress(*args):
        pass

    def cleanup(ctx, **kwargs):
        ctx.input.close()
        ctx.input = ctx.img_rgb = ctx.img_colorized = ctx.upscaled = None

    def save(ctx, *args):
        time.sleep(0.02)
        ctx.result.close()
        ctx.result = None
        return True

    translator = SimpleNamespace(
        _check_cancelled=lambda: None, verbose=False, save_quality=95,
        _run_detection=detection, _run_ocr=ocr, _report_progress=progress,
        _save_editor_base_if_needed=lambda *args: None,
        _cleanup_context_memory=cleanup, _save_and_cleanup_context=save,
        _current_save_info={'test': True}, save_text=False, text_output_file=None,
        ignore_errors=False,
    )
    pipeline = ConcurrentPipeline(translator, batch_size=1)
    config = SimpleNamespace(colorizer=SimpleNamespace(colorizer=SimpleNamespace(value='none')),
                             upscale=SimpleNamespace(upscale_ratio=None))
    paths = []
    for i in range(12):
        path = tmp_path / f'{i}.png'
        Image.new('RGB', (8, 8)).save(path)
        paths.append(str(path))
    with patch('manga_translator.rendering.text_render._ensure_qt_runtime'):
        results = asyncio.run(asyncio.wait_for(pipeline.process_batch(paths, [config] * 12), 10))
    assert len(results) == 12
    assert max(loaded) <= 4
    assert 4 in loaded
    assert pipeline.stats['rendering'] == 12
    assert not pipeline.base_contexts
