import asyncio
import threading
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from manga_translator.utils import Context
from manga_translator.utils.concurrent_pipeline import ConcurrentPipeline


@pytest.mark.parametrize('remaining', [0, 1, 2])
@pytest.mark.parametrize('inpaint_first', [False, True])
def test_filtered_regions_redo_before_render(remaining, inpaint_first):
    original = np.zeros((32, 32, 3), dtype=np.uint8)
    regions = [object(), object()]
    ctx = Context()
    ctx.image_name = 'page.png'
    ctx.img_rgb = original.copy()
    ctx.text_regions = regions[:]
    ctx._initial_region_ids = {id(region) for region in regions}
    started = threading.Event()
    resume = threading.Event()
    calls = []

    async def translate(batch, size):
        ctx.text_regions = regions[:remaining]
        return batch

    async def mask(config, context):
        count = len(context.text_regions)
        calls.append(count)
        # Snapshot before translation mutates the shared context.
        if not inpaint_first and len(calls) == 1:
            started.set()
            assert await asyncio.to_thread(resume.wait, 5)
        return np.full((32, 32), count, dtype=np.uint8)

    async def inpaint(config, context):
        return np.repeat(context.mask[:, :, None], 3, axis=2)

    translator = SimpleNamespace(_check_cancelled=lambda: None,
                                 _batch_translate_contexts=translate,
                                 _run_mask_refinement=mask, _run_inpainting=inpaint,
                                 ignore_errors=False)
    pipeline = ConcurrentPipeline(translator)
    pipeline.total_images = 1
    pipeline.base_contexts[ctx.image_name] = ctx
    pipeline.inpaint_queue.put((ctx.image_name, None, False))
    pipeline.detection_ocr_done = True
    thread = threading.Thread(target=pipeline._inpaint_thread, daemon=True)
    thread.start()
    try:
        if inpaint_first:
            import time
            deadline = time.monotonic() + 5
            while not pipeline.inpaint_done and time.monotonic() < deadline:
                threading.Event().wait(0.01)
            assert pipeline.inpaint_done
        else:
            assert started.wait(5)
        asyncio.run(pipeline._process_translation_batch([(ctx, None)]))
        pipeline.translation_thread_done = True
        resume.set()
        thread.join(8)
        assert not thread.is_alive()
        assert pipeline.render_queue.qsize() == 1
        assert not pipeline.pending_redo
        assert pipeline.stats['inpaint'] == 1
        assert np.all(ctx.img_inpainted == remaining)
    finally:
        pipeline.stop_workers = True
        resume.set()
        thread.join(3)


def test_detection_publishes_first_inpaint_before_fast_translation(tmp_path):
    regions = [object(), object()]

    async def detect(config, ctx):
        return regions, None, None

    async def ocr(config, ctx):
        return regions

    async def merge(config, ctx):
        return regions[:]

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

    def finish_translation_at_publication(image_name, config):
        assert pipeline.inpaint_queue.qsize() == 1
        ctx = pipeline.base_contexts[image_name]
        errors = []

        def run():
            try:
                asyncio.run(pipeline._process_translation_batch([(ctx, config)]))
            except BaseException as error:
                errors.append(error)

        thread = threading.Thread(target=run)
        thread.start()
        thread.join(5)
        assert not thread.is_alive()
        assert not errors

    pipeline._enqueue_translation_task = finish_translation_at_publication
    try:
        asyncio.run(pipeline._detection_ocr_async([str(source)], [config]))
        assert not pipeline.has_critical_error
        assert [pipeline.inpaint_queue.get_nowait()[2] for _ in range(2)] == [False, True]
    finally:
        for ctx in pipeline.base_contexts.values():
            ctx.input.close()
