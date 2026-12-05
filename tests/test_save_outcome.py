import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PIL import Image

from manga_translator.manga_translator import MangaTranslator
from manga_translator.utils import Context
from manga_translator.utils.concurrent_pipeline import ConcurrentPipeline


@pytest.mark.parametrize('overwrite', [False, True])
@pytest.mark.parametrize('outcome', ['saved', 'existing', 'failure'])
def test_real_save_outcome(tmp_path, overwrite, outcome):
    backend = MangaTranslator.__new__(MangaTranslator)
    backend.save_quality = 95
    backend._update_translation_map = Mock()
    output = tmp_path / 'output.png'
    if outcome == 'failure':
        blocker = tmp_path / 'not_a_directory'
        blocker.write_text('blocker', encoding='utf-8')
        output = blocker / 'output.png'
    elif outcome == 'existing':
        Image.new('RGB', (8, 8), 'blue').save(output)
    backend._calculate_output_path = lambda *args: str(output)
    ctx = Context()
    ctx.image_name = str(tmp_path / 'source.png')
    ctx.input = Image.new('RGB', (8, 8), 'red')
    ctx.result = ctx.input.copy()
    try:
        result = backend._save_and_cleanup_context(ctx, {'overwrite': overwrite})
        assert result is (outcome != 'failure')
        assert ctx.success is (outcome != 'failure')
        assert bool(ctx.translation_error) is (outcome == 'failure')
        assert ctx.result is None
        if outcome != 'failure':
            with Image.open(output) as saved:
                expected = (0, 0, 255) if outcome == 'existing' and not overwrite else (255, 0, 0)
                assert saved.getpixel((0, 0)) == expected
        assert backend._update_translation_map.call_count == int(
            outcome != 'failure' and not (outcome == 'existing' and not overwrite)
        )
    finally:
        ctx.input.close()


def test_pipeline_real_files_preserve_save_failure(tmp_path):
    backend = MangaTranslator.__new__(MangaTranslator)
    backend.save_quality = 95
    backend.verbose = False
    backend.ignore_errors = False
    backend.save_text = False
    backend.text_output_file = None
    backend._current_save_info = {'overwrite': False}
    backend._check_cancelled = lambda: None
    backend._save_editor_base_if_needed = lambda *args: None
    backend._update_translation_map = Mock()
    blocker = tmp_path / 'not_a_directory'
    blocker.write_text('blocker', encoding='utf-8')
    output_dir = tmp_path / 'output'
    output_dir.mkdir()
    backend._calculate_output_path = lambda name, info: str(
        (blocker if Path(name).name == '11.png' else output_dir) / Path(name).name
    )

    async def detect(*args):
        return [], None, None

    async def ocr(*args):
        return []

    progress_events = []

    async def progress(state, *args):
        progress_events.append(state)

    def cleanup(ctx, **kwargs):
        ctx.input.close()
        ctx.input = ctx.img_rgb = ctx.img_colorized = ctx.upscaled = None

    backend._run_detection = detect
    backend._run_ocr = ocr
    backend._report_progress = progress
    backend._cleanup_context_memory = cleanup
    config = SimpleNamespace(colorizer=SimpleNamespace(colorizer=SimpleNamespace(value='none')),
                             upscale=SimpleNamespace(upscale_ratio=None))
    paths = []
    for index in range(12):
        path = tmp_path / f'{index}.png'
        Image.new('RGB', (16, 16), 'red').save(path)
        paths.append(path.as_posix())
    pipeline = ConcurrentPipeline(backend, batch_size=1)
    with patch('manga_translator.rendering.text_render._ensure_qt_runtime'):
        results = asyncio.run(asyncio.wait_for(pipeline.process_batch(paths, [config] * 12), 15))
    assert len(results) == 12
    assert sum(ctx.success is True for ctx in results) == 11
    assert sum(bool(ctx.translation_error) for ctx in results) == 1
    assert sum(ctx.success is False for ctx in results) == 1
    assert pipeline._get_failed_count() == 1
    assert progress_events[-1] == 'batch:1:12:12:1'
    for index in range(12):
        if index != 11:
            with Image.open(output_dir / f'{index}.png') as saved:
                assert saved.size == (16, 16)
                assert saved.getpixel((0, 0)) == (255, 0, 0, 255)
