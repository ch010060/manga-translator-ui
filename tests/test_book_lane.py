"""--book-lane: one translator reused across books, per-book state reset, one event per book."""
import asyncio
import os
import json
import io
import logging
import types
import unittest
from pathlib import Path
from unittest import mock
import pytest

from manga_translator.mode import local


@pytest.fixture(autouse=True)
def isolate_cli_logging(monkeypatch):
    # translate_files runs in-process here. CLI startup would otherwise install
    # application filters on pytest's shared capture handlers for later tests.
    monkeypatch.setattr('manga_translator.utils.init_logging', lambda: None)
    monkeypatch.setattr('manga_translator.utils.set_log_level', lambda level: None)
    logger = logging.getLogger('manga_translator')
    monkeypatch.setattr(logger, 'handlers', [logging.StreamHandler(io.StringIO())])
    old_level = logger.level
    try:
        yield
    finally:
        logger.setLevel(old_level)


@pytest.mark.parametrize('warnings', [0, 1, None])
def test_direct_mode_emits_explicit_warning_receipt(tmp_path, capsys, warnings):
    book = tmp_path/'book'
    book.mkdir()
    stats = dict(success=1, failed=0, skipped=0, total=1, error=None)
    if warnings is not None:
        stats['warnings'] = warnings
    args = types.SimpleNamespace(input=[str(book)], output=None, subprocess=False, book_lane=False)
    with mock.patch('desktop_qt_ui.services.config_service.ConfigService'), \
         mock.patch.object(local, 'translate_files', mock.AsyncMock(return_value=stats)):
        asyncio.run(local.run_local_mode(args))
    events = [json.loads(line[len(local.LANE_EVENT_PREFIX):]) for line in capsys.readouterr().out.splitlines()
              if line.startswith(local.LANE_EVENT_PREFIX)]
    assert len(events) == 1
    assert events[0]['book'] == str(book.resolve())
    assert events[0]['warnings'] is warnings
    assert events[0]['success'] == events[0]['total'] == 1


def test_real_sakura_fallback_reaches_cli_statistics(tmp_path, capsys):
    import httpx
    import openai
    from PIL import Image
    import manga_translator
    from manga_translator.args import create_parser
    from manga_translator.translators.sakura import SakuraTranslator
    from manga_translator.utils import Context
    from manga_translator.manga_translator import MangaTranslator
    from desktop_qt_ui.services.config_service import ConfigService

    class Translator:
        def __init__(self, params=None):
            pass

        def set_cancel_check_callback(self, callback):
            pass

        async def translate_batch(self, images, **kwargs):
            backend = MangaTranslator.__new__(MangaTranslator)
            backend.ignore_errors = False
            backend.all_page_translations = []
            backend._check_cancelled = lambda: None
            backend._report_progress = mock.AsyncMock()
            backend._load_and_prepare_prompts = mock.AsyncMock(side_effect=lambda config, ctx: ctx)
            backend._apply_post_translation_processing = mock.AsyncMock(side_effect=lambda ctx, config: ctx.text_regions)
            backend._build_page_context_entries = lambda ctx: []
            backend._prune_context_history = lambda: None
            backend._should_filter_identical_translation = lambda *args: False

            async def translate_texts(texts, config, ctx, *args, **kwargs):
                sakura = SakuraTranslator()
                sakura._request_translation = mock.AsyncMock(side_effect=openai.APIConnectionError(
                    request=httpx.Request('POST', 'http://test/v1')))
                return await sakura.translate('JPN', 'CHS', texts, ctx=ctx)

            backend._batch_translate_texts = translate_texts
            contexts = []
            for image, config in images:
                ctx = Context()
                ctx.image_name = str(image) if isinstance(image, str) else image.name
                ctx.text_regions = [types.SimpleNamespace(text='テスト')]
                config.translator.enable_post_translation_check = False
                translated = await backend._batch_translate_contexts([(ctx, config)], batch_size=1)
                assert translated[0][0] is ctx
                assert ctx.text_regions[0].translation == 'テスト'
                ctx.success = True  # Saved image can succeed while translation used source fallback.
                contexts.append(ctx)
            return contexts

    book = tmp_path / 'book'
    book.mkdir()
    Image.new('RGB', (8, 8)).save(book / 'page.png')
    args = create_parser().parse_args(['local', '-i', str(book), '--save-to-source-dir',
                                      '--source-result-dir', 'result', '--no-recursive'])
    with mock.patch.object(manga_translator, 'MangaTranslator', Translator):
        stats = asyncio.run(local.translate_files(args.input, None,
            ConfigService(str(Path(__file__).resolve().parents[1])), args=args))
    assert stats['error'] is None
    assert (stats['success'], stats['failed'], stats['warnings']) == (1, 0, 1)
    assert Path(stats['warning_pages'][0]).name == 'page.png'
    assert '翻译需检查（含原文回退）: 1 张' in capsys.readouterr().out


class BookLaneTests(unittest.TestCase):
    def test_lane_emits_warning_pages_without_turning_saved_outputs_into_failures(self):
        translator = mock.Mock()

        async def translate(*args, **kwargs):
            return dict(translator=translator, success=1, failed=0, skipped=0, total=1,
                        warnings=1, warning_pages=['A/page.png'])

        args = types.SimpleNamespace(input=['A'])
        with mock.patch.object(local, 'translate_files', translate), mock.patch('builtins.print') as printed:
            result = asyncio.run(local.run_book_lane(args, None))
        events = [json.loads(c.args[0][len(local.LANE_EVENT_PREFIX):]) for c in printed.call_args_list
                  if c.args and str(c.args[0]).startswith(local.LANE_EVENT_PREFIX)]
        self.assertEqual(result, 0)
        self.assertEqual(events[0]['warnings'], 1)
        self.assertEqual(events[0]['warning_pages'], ['A/page.png'])
        self.assertEqual(events[0]['failed'], 0)

    def test_lane_accepts_next_book_from_stdin_and_reuses_translator(self):
        translator = mock.Mock()
        seen = []

        async def translate(paths, *args, **kwargs):
            seen.append((paths, kwargs['translator']))
            return dict(translator=translator, success=1, failed=0, skipped=0, total=1)

        args = types.SimpleNamespace(input=['A'], book_lane_stdin=True)
        with mock.patch.object(local, 'translate_files', translate), \
             mock.patch('sys.stdin', io.StringIO(json.dumps('書本 B') + '\n')), \
             mock.patch('builtins.print'):
            result = asyncio.run(local.run_book_lane(args, None))
        self.assertEqual(result, 0)
        self.assertEqual(seen, [(['A'], None), (['書本 B'], translator)])
        self.assertEqual(translator.end_book.call_count, 2)

    def test_lane_reuses_translator_and_isolates_books(self):
        created, seen = [], []

        class FakeTranslator:
            def __init__(self):
                self.ended = 0
                created.append(self)

            def end_book(self):
                self.ended += 1

        async def fake_translate_files(paths, out, cfg, verbose=False, overwrite=False, args=None, translator=None,
                                       cancel_check=None):
            seen.append((tuple(paths), translator))
            if paths[0] == 'B':
                raise RuntimeError('boom')
            translator = translator or FakeTranslator()
            return {'success': 2, 'failed': 0, 'skipped': 0, 'total': 2, 'translator': translator}

        args = types.SimpleNamespace(input=['A', 'B', 'C'], output=None)
        with mock.patch.object(local, 'translate_files', fake_translate_files), \
                mock.patch('builtins.print') as printed:
            failed = asyncio.run(local.run_book_lane(args, config_service=None))

        # each book is its own call (no cross-book batching); one translator for the whole lane
        self.assertEqual([p for p, _ in seen], [('A',), ('B',), ('C',)])
        self.assertEqual(len(created), 1)
        self.assertIs(seen[1][1], created[0])
        self.assertIs(seen[2][1], created[0])
        self.assertEqual(created[0].ended, 3)  # end_book after every book, even the failing one
        events = [json.loads(c.args[0][len(local.LANE_EVENT_PREFIX):]) for c in printed.call_args_list
                  if c.args and str(c.args[0]).startswith(local.LANE_EVENT_PREFIX)]
        self.assertEqual([e['error'] is None for e in events], [True, False, True])
        self.assertEqual(failed, 1)

    def test_end_book_resets_book_state_but_not_models(self):
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator import translators
        t = MangaTranslator.__new__(MangaTranslator)
        t._batch_contexts, t._batch_configs = [1], [2]
        t.all_page_translations, t._original_page_texts = [{'a': 'b'}], [{'a': 'a'}]
        t._colorizer_history_images, t._current_image_context = ['img'], {'subfolder': 'x'}
        t._saved_image_contexts = {'md5': {}}
        t._cleanup_gpu_memory = lambda aggressive=False: None
        cached = mock.Mock()
        with mock.patch.dict(translators.translator_cache, {'k': cached}, clear=False):
            t.end_book()
        self.assertEqual((t._batch_contexts, t._batch_configs, t.all_page_translations,
                          t._original_page_texts, t._colorizer_history_images, t._saved_image_contexts),
                         ([], [], [], [], [], {}))
        self.assertIsNone(t._current_image_context)
        cached.set_prev_context.assert_called_once_with('')


if __name__ == '__main__':
    unittest.main()


class BookLaneMemoryAndErrorTests(unittest.TestCase):
    """GPT review P0-1 (RAM limit honoured in lanes) and P0-2 (no silent success on batch errors)."""

    def run_lane(self, fake_translate_files, over_after_books=None, over_during=None, books=('A', 'B', 'C')):
        started = []
        state = {'books_done': 0, 'current': None}

        def over():
            if over_during is not None and state['current'] == over_during:
                return 'system memory 96.0% > 95'
            if over_after_books is not None and state['books_done'] >= over_after_books:
                return 'system memory 96.0% > 95'
            return None

        def guard(percent, mb):
            self.assertEqual((percent, mb), (95, 0))  # the lane honours the configured limits
            return over

        async def tracking(paths, *a, **k):
            started.append(paths[0])
            state['current'] = paths[0]
            try:
                return await fake_translate_files(paths, *a, **k)
            finally:
                state['books_done'] += 1
                state['current'] = None

        args = types.SimpleNamespace(input=list(books), output=None, memory_percent=95, memory_limit=0)
        with mock.patch.object(local, 'translate_files', tracking), \
                mock.patch.object(local, 'memory_guard', guard), \
                mock.patch('builtins.print') as printed:
            result = asyncio.run(local.run_book_lane(args, config_service=None))
        events = [json.loads(c.args[0][len(local.LANE_EVENT_PREFIX):]) for c in printed.call_args_list
                  if c.args and str(c.args[0]).startswith(local.LANE_EVENT_PREFIX)]
        return result, started, events

    def test_memory_limit_interrupts_book_at_boundary_and_stops_lane(self):
        async def fake(paths, *a, cancel_check=None, translator=None, **k):
            if paths[0] == 'B':
                self.assertTrue(cancel_check())  # translate_batch polls this at batch/page boundaries
                raise asyncio.CancelledError('Task cancelled')
            return {'success': 2, 'failed': 0, 'skipped': 0, 'total': 2, 'translator': mock.Mock()}

        result, started, events = self.run_lane(fake, over_during='B')  # RAM crosses the limit inside B
        self.assertEqual(result, local.LANE_MEMORY_EXIT)
        self.assertEqual(started, ['A', 'B'])  # C is never taken
        self.assertEqual([(e['event'], e.get('interrupted')) for e in events],
                         [('book_done', None), ('book_done', 'memory'), ('lane_exit', None)])
        self.assertIn('interrupted', events[1]['error'])
        self.assertEqual(events[2]['remaining'], [os.path.abspath('C')])

    def test_memory_limit_between_books_does_not_take_next_book(self):
        async def fake(paths, *a, **k):
            return {'success': 2, 'failed': 0, 'skipped': 0, 'total': 2, 'translator': mock.Mock()}

        result, started, events = self.run_lane(fake, over_after_books=1)
        self.assertEqual(result, local.LANE_MEMORY_EXIT)
        self.assertEqual(started, ['A'])
        self.assertEqual(events[-1]['event'], 'lane_exit')
        self.assertEqual(events[-1]['remaining'], [os.path.abspath('B'), os.path.abspath('C')])

    def test_batch_error_reported_in_event(self):
        async def fake(paths, *a, **k):
            return {'success': 0, 'failed': 3, 'skipped': 0, 'total': 3, 'translator': mock.Mock(),
                    'error': 'RuntimeError: boom'}

        result, _, events = self.run_lane(fake, books=('A',))
        self.assertEqual(result, 1)
        self.assertEqual((events[0]['error'], events[0]['failed']), ('RuntimeError: boom', 3))


class TranslateFilesErrorCountTests(unittest.TestCase):
    """A translate_batch exception must count the pending pages as failed (was 0 before)."""

    def test_exception_counts_pending_pages(self):
        import tempfile
        from pathlib import Path
        from PIL import Image
        import manga_translator
        from manga_translator.args import create_parser
        from desktop_qt_ui.services.config_service import ConfigService

        class FailingTranslator:
            def __init__(self, params=None):
                pass

            def set_cancel_check_callback(self, callback):
                pass

            async def translate_batch(self, *a, **k):
                raise RuntimeError('boom')

        root = Path(__file__).resolve().parents[1]
        for existing in (0, 1):
            with tempfile.TemporaryDirectory() as tmp:
                book = Path(tmp) / 'book'
                (book / 'result').mkdir(parents=True)
                for name in ('001.png', '002.png', '003.png'):
                    Image.new('RGB', (8, 8), 'white').save(book / name)
                for name in ('001.png',)[:existing]:  # partial valid output + no-overwrite
                    Image.new('RGB', (8, 8), 'red').save(book / 'result' / name)
                args = create_parser().parse_args(['local', '-i', str(book), '--save-to-source-dir',
                                                   '--source-result-dir', 'result', '--no-recursive',
                                                   '--no-overwrite'])
                with mock.patch.object(manga_translator, 'MangaTranslator', FailingTranslator), \
                        mock.patch('builtins.print'):
                    stats = asyncio.run(local.translate_files(
                        args.input, None, ConfigService(str(root)), overwrite=False, args=args))
                self.assertEqual(stats['success'], 0)
                self.assertGreater(stats['failed'], 0)
                self.assertEqual(stats['failed'] + stats['skipped'], 3)
                self.assertIn('RuntimeError', stats['error'])
