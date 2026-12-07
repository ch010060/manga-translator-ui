"""Contract test ensuring ConcurrentPipeline exits without artificial book-tail sleeps."""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from manga_translator.utils.concurrent_pipeline import ConcurrentPipeline


def test_pipeline_exits_promptly_after_last_page_without_tail_sleep(tmp_path):
    async def detection(config, ctx):
        return [], None, None

    async def ocr(config, ctx):
        return []

    async def progress(*args):
        pass

    def cleanup(ctx, **kwargs):
        if getattr(ctx, 'input', None) is not None:
            ctx.input.close()
        ctx.input = ctx.img_rgb = ctx.img_colorized = ctx.upscaled = None

    def save(ctx, *args):
        if getattr(ctx, 'result', None) is not None:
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
    config = SimpleNamespace(
        colorizer=SimpleNamespace(colorizer=SimpleNamespace(value='none')),
        upscale=SimpleNamespace(upscale_ratio=None),
    )
    path = tmp_path / '001.png'
    Image.new('RGB', (8, 8)).save(path)

    started = time.perf_counter()
    with patch('manga_translator.rendering.text_render._ensure_qt_runtime'):
        results = asyncio.run(asyncio.wait_for(pipeline.process_batch([str(path)], [config]), 5))
    elapsed = time.perf_counter() - started

    assert len(results) == 1
    assert pipeline.stats['rendering'] == 1
    # Previously blocked >=1.0s in _render_async and 0.5s in _inpaint_async.
    assert elapsed < 0.4, f'Expected prompt book-tail exit (<0.4s), got {elapsed:.3f}s'
