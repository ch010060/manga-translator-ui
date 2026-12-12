import asyncio
import threading
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from manga_translator.utils import Context
from manga_translator.utils.concurrent_pipeline import ConcurrentPipeline


def make_pipeline(remaining=2, *, cached=False, failure=None, ignore=False):
    ctx = Context()
    ctx.image_name = 'page.png'
    ctx.img_rgb = np.zeros((8, 8, 3), dtype=np.uint8)
    ctx.text_regions = [object(), object()]
    ctx.mask = np.full((8, 8), 2, dtype=np.uint8) if cached else None
    calls = []

    def stage(name):
        calls.append(name)
        if failure == name:
            raise RuntimeError(name)
        if failure == 'cancel-' + name:
            raise asyncio.CancelledError()

    async def translate(batch, size):
        assert pipeline.inpaint_queue.empty()
        stage('translation')
        if failure == 'missing':
            return batch[:-1]
        if failure == 'reported':
            ctx.translation_error = 'failed'
        del ctx.text_regions[remaining:]
        return batch

    async def mask(config, context):
        stage('mask-generation')
        return np.full((8, 8), len(context.text_regions), dtype=np.uint8)

    async def inpaint(config, context):
        stage('inpainting')
        return np.repeat(context.mask[:, :, None], 3, axis=2)

    def mark(context, error, stage):
        context.translation_error = stage
        return context

    translator = SimpleNamespace(
        _check_cancelled=lambda: None, _batch_translate_contexts=translate,
        _run_mask_refinement=mask, _run_inpainting=inpaint,
        _mark_context_failure=mark, ignore_errors=ignore,
    )
    pipeline = ConcurrentPipeline(translator)
    pipeline.total_images = 1
    pipeline.base_contexts[ctx.image_name] = ctx
    pipeline._enqueue_translation_task(ctx.image_name, None)
    pipeline.detection_ocr_done = True
    return pipeline, ctx, calls


def drain(pipeline):
    # A partial final batch must publish its pages before the stop sentinel.
    asyncio.run(pipeline._translation_async())
    assert not pipeline.inpaint_queue.empty()
    worker = threading.Thread(target=pipeline._inpaint_thread, daemon=True)
    worker.start()
    worker.join(3)
    if worker.is_alive():
        pipeline.stop_workers = True
        pytest.fail('inpaint worker did not terminate')


@pytest.mark.parametrize('remaining', [0, 1, 2])
@pytest.mark.parametrize('cached', [False, True])
def test_inpaint_once_with_final_regions(remaining, cached):
    pipeline, ctx, calls = make_pipeline(remaining, cached=cached)
    drain(pipeline)
    expected = ['translation']
    if remaining:
        if not cached or remaining != 2:
            expected.append('mask-generation')
        expected.append('inpainting')
    else:
        assert ctx.mask is None
        assert not np.shares_memory(ctx.img_rgb, ctx.img_inpainted)
    assert calls == expected
    assert np.all(ctx.img_inpainted == remaining)
    assert pipeline.stats['inpaint'] == 1
    assert pipeline.render_queue.get_nowait()[0] is ctx
    assert pipeline.render_queue.empty()
    assert pipeline.inpaint_queue.empty()


@pytest.mark.parametrize('failure', ['translation', 'missing', 'mask-generation', 'inpainting'])
@pytest.mark.parametrize('ignore', [False, True])
def test_deferred_failure_policy(failure, ignore):
    pipeline, ctx, calls = make_pipeline(failure=failure, ignore=ignore)
    drain(pipeline)
    assert pipeline.has_critical_error is not ignore
    if ignore:
        assert pipeline.failed_images == {ctx.image_name}
        assert ctx.translation_error == ('translation' if failure == 'missing' else failure)
        assert pipeline.render_queue.get_nowait()[0] is ctx
    else:
        assert pipeline.stop_workers
        assert isinstance(pipeline.critical_error_exception, (RuntimeError, ValueError))
    assert pipeline.render_queue.empty()
    assert calls[-1] == ('translation' if failure == 'missing' else failure)


def test_reported_translation_failure_skips_model():
    pipeline, ctx, calls = make_pipeline(failure='reported', ignore=True)
    drain(pipeline)
    assert calls == ['translation']
    assert pipeline.failed_images == {ctx.image_name}
    assert pipeline.render_queue.get_nowait()[0] is ctx
    assert pipeline.render_queue.empty()


@pytest.mark.parametrize('stage', ['translation', 'mask-generation', 'inpainting'])
def test_cancel_never_publishes_partial_page(stage):
    pipeline, ctx, calls = make_pipeline(failure='cancel-' + stage, ignore=True)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(pipeline._translation_async())
        asyncio.run(pipeline._inpaint_async())
    assert calls[-1] == stage
    assert pipeline.stop_workers
    assert pipeline.render_queue.empty()
    assert not pipeline.failed_images


@pytest.mark.parametrize('has_text', [True, False])
def test_detection_defers_inpaint_until_translation(tmp_path, has_text):
    regions = [object(), object()]

    async def detect(config, ctx):
        return regions, None, None

    async def ocr(config, ctx):
        return regions

    async def merge(config, ctx):
        return regions[:] if has_text else []

    async def translate(batch, size):
        batch[0][0].text_regions = regions[:1]
        return batch

    translator = SimpleNamespace(_check_cancelled=lambda: None, verbose=False, save_quality=95,
                                 _run_detection=detect, _run_ocr=ocr, _run_textline_merge=merge,
                                 _batch_translate_contexts=translate,
                                 _save_editor_base_if_needed=lambda *args: None, ignore_errors=False)
    pipeline = ConcurrentPipeline(translator)
    config = SimpleNamespace(colorizer=SimpleNamespace(colorizer=SimpleNamespace(value='none')),
                             upscale=SimpleNamespace(upscale_ratio=None))
    source = tmp_path / 'page.png'
    Image.new('RGB', (16, 16)).save(source)

    try:
        asyncio.run(pipeline._detection_ocr_async([str(source)], [config]))
        assert not pipeline.has_critical_error
        assert pipeline.inpaint_queue.empty()
        if has_text:
            assert pipeline.render_queue.empty()
            asyncio.run(pipeline._translation_async())
            ctx, _ = pipeline.inpaint_queue.get_nowait()
            assert ctx.text_regions == regions[:1]
            assert pipeline.inpaint_queue.get_nowait() is None
            assert pipeline.inpaint_queue.empty()
        else:
            assert pipeline.translation_queue.empty()
            assert pipeline.render_queue.qsize() == 1
    finally:
        for ctx in pipeline.base_contexts.values():
            ctx.input.close()


def test_cancel_in_last_worker_reaches_batch_caller(monkeypatch):
    pipeline, page, _ = make_pipeline(failure='cancel-inpainting', ignore=True)
    monkeypatch.setattr('manga_translator.rendering.text_render._ensure_qt_runtime', lambda: None)
    monkeypatch.setattr(pipeline, '_detection_ocr_thread', lambda *args: None)
    monkeypatch.setattr(pipeline, '_translation_thread', lambda: None)
    monkeypatch.setattr(pipeline, '_render_thread', lambda: None)
    pipeline.inpaint_queue.put((page, None))
    pipeline.inpaint_queue.put(None)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(pipeline.process_batch([page.image_name], [None]))
    assert pipeline.render_queue.empty()


def test_failed_page_does_not_block_next_page():
    pipeline, first, calls = make_pipeline(ignore=True)
    second = Context()
    second.image_name = 'second.png'
    second.text_regions = [object()]
    pipeline.total_images = 2
    pipeline.base_contexts[second.image_name] = second
    pipeline._enqueue_translation_task(second.image_name, None)
    inpaint = pipeline.translator._run_inpainting

    async def fail_first(config, context):
        if context is first:
            raise RuntimeError('first page failed')
        return await inpaint(config, context)

    pipeline.translator._run_inpainting = fail_first
    drain(pipeline)
    assert pipeline.failed_images == {first.image_name}
    assert pipeline.render_queue.get_nowait()[0] is first
    assert pipeline.render_queue.get_nowait()[0] is second
    assert pipeline.render_queue.empty()
    assert np.all(second.img_inpainted == 1)
    assert calls.count('translation') == 1
