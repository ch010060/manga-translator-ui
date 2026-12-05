import asyncio
from unittest.mock import AsyncMock, Mock, patch

import numpy as np
import pytest
from PIL import Image

from manga_translator.manga_translator import MangaTranslator
from manga_translator.utils.mangalens_detector import MangaLensBubbleDetector
from manga_translator.utils import Context
from manga_translator.utils.concurrent_pipeline import ConcurrentPipeline


@pytest.mark.parametrize('extension', ['png', 'jpg', 'webp', 'avif'])
def test_real_sidecar_save_and_model_path_load(tmp_path, extension):
    backend = MangaTranslator.__new__(MangaTranslator)
    backend.save_quality = 100
    backend.verbose = False
    source = tmp_path / f'source.{extension}'
    destination = tmp_path / f'inpainted.{extension}'
    pixels = np.zeros((32, 32, 3), np.uint8)
    pixels[:, :] = (220, 40, 20)
    Image.fromarray(pixels).save(source)
    with patch('manga_translator.manga_translator.get_inpainted_path', return_value=str(destination)):
        saved_path = backend._save_inpainted_image(str(source), pixels)
    assert saved_path == str(destination)
    with Image.open(destination) as saved:
        assert saved.size == (32, 32)
        assert np.max(np.abs(np.asarray(saved.convert('RGB')).astype(int) - pixels)) < 10
    loaded = MangaLensBubbleDetector._load_input_image(source)
    assert loaded.shape == pixels.shape
    assert np.max(np.abs(loaded.astype(int) - pixels)) < 10


@pytest.mark.parametrize('extension', ['png', 'avif'])
def test_render_pipeline_writes_real_sidecar(tmp_path, extension):
    backend = MangaTranslator.__new__(MangaTranslator)
    backend.save_quality = 100
    backend.verbose = False
    backend.ignore_errors = False
    backend.save_text = True
    backend.text_output_file = None
    backend._current_save_info = {'overwrite': True}
    backend._check_cancelled = lambda: None
    backend._cleanup_context_memory = lambda *args, **kwargs: None
    backend._save_text_to_file = Mock()
    backend._report_progress = AsyncMock()
    backend._update_translation_map = Mock()
    backend._calculate_output_path = lambda *args: str(tmp_path / 'translated.png')
    ctx = Context()
    ctx.image_name = str(tmp_path / f'source.{extension}')
    ctx.input = Image.new('RGB', (32, 32), (220, 40, 20))
    ctx.input.save(ctx.image_name)
    ctx.img_rgb = np.array(ctx.input)
    ctx.img_inpainted = ctx.img_rgb.copy()
    ctx.text_regions = []
    pipeline = ConcurrentPipeline(backend)
    pipeline.total_images = 1
    pipeline.base_contexts[ctx.image_name] = ctx
    pipeline.render_queue.put((ctx, None))
    sidecar = tmp_path / f'inpainted.{extension}'
    try:
        with patch('manga_translator.manga_translator.get_inpainted_path', return_value=str(sidecar)):
            asyncio.run(asyncio.wait_for(pipeline._render_async(), 5))
        assert not pipeline.has_critical_error
        assert len(pipeline._results) == 1
        assert ctx.success is True
        with Image.open(sidecar) as saved:
            assert saved.size == (32, 32)
            assert saved.convert('RGB').getpixel((0, 0))[0] > 200
    finally:
        ctx.input.close()
