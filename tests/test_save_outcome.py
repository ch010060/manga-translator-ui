import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PIL import Image

from manga_translator.manga_translator import MangaTranslator
from manga_translator.utils import Context
from manga_translator.utils.concurrent_pipeline import ConcurrentPipeline
from manga_translator.mode.local import _should_skip_existing_cli_file
from scripts.batch_retry import pending_pages, set_pending


@pytest.mark.parametrize('count', [1, 2, 3])
def test_batch_retry_requires_complete_reply_for_mapped_pages(count):
    blank, page, merged = Context(), Context(), Context()
    merged.translation_warning = 'fallback'
    MangaTranslator._record_batch_retry_attempt(
        [(blank, None), (page, None)], [(1, 0), (1, 1)], ['ok'] * count, merged)
    assert not blank.retry_translation_attempted and not blank.translation_warning
    assert bool(page.retry_translation_attempted) == (count == 2)
    assert 'fallback' in page.translation_warning


def test_gui_subprocess_does_not_loop_on_failed_retry(monkeypatch):
    from manga_translator.mode import subprocess_manager as manager
    monkeypatch.setenv('MANGA_BATCH_RETRY', '1')
    replies = [
        dict(status='success', completed=[], failed=['warning.png']),
        dict(status='success', completed=['next.png'], failed=[]),
    ]
    with patch.object(manager.multiprocessing, 'Queue') as queue, \
            patch.object(manager.multiprocessing, 'Process') as process:
        queue.return_value.get.side_effect = replies
        process.return_value.is_alive.return_value = False
        process.return_value.start.side_effect = [None, None]
        counts = asyncio.run(manager.translate_with_subprocess(
            ['warning.png', 'next.png'], '.', {}, None, False, False))
        assert counts == (1, 1)
        assert process.call_args.kwargs['args'][0] == ['next.png']


def test_gui_retry_persists_until_valid_replacement(tmp_path, monkeypatch):
    monkeypatch.setenv('MANGA_BATCH_RETRY', '1')
    backend = MangaTranslator.__new__(MangaTranslator)
    backend.save_quality = 95
    info = dict(save_to_source_dir=True, source_result_dir='result', format='png', overwrite=False)
    result = tmp_path / 'result'
    source = tmp_path / '警告.jpg'
    output = result / '警告.png'

    def save(warning=None, attempted=True):
        ctx = Context()
        ctx.image_name = str(source)
        ctx.translation_warning = warning
        ctx.retry_translation_attempted = attempted
        ctx.result = Image.new('RGB', (8, 8), 'blue' if warning else 'red')
        return backend._save_and_cleanup_context(ctx, info)

    assert save('source fallback')
    original = output.read_bytes()
    assert pending_pages(result) == {source.name}
    assert not _should_skip_existing_cli_file(str(source), {}, backend, info)[0]
    with patch.object(backend, '_save_translated_image') as publish:
        assert not save('still warned')
        publish.assert_not_called()
    assert output.read_bytes() == original
    assert pending_pages(result) == {source.name}
    assert not save(attempted=False)
    with patch('manga_translator.manga_translator.save_pil_image',
               side_effect=lambda image, path, **kw: Path(path).write_bytes(b'broken')):
        assert not save()
    assert output.read_bytes() == original
    assert pending_pages(result) == {source.name}
    set_pending(result, 'other.png', True)
    assert save()
    assert output.read_bytes() != original
    assert pending_pages(result) == {'other.png'}
    assert _should_skip_existing_cli_file(str(source), {}, backend, info)[0]
    set_pending(result, 'other.png', False)
    assert set(p.name for p in result.iterdir()) == {'警告.png', 'translation_map.json'}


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
