"""GUI archiving: real QProcess/QThread lifecycle on disposable book copies."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from PyQt6.QtCore import Qt, QSettings
from PyQt6.QtWidgets import QApplication, QMessageBox

sys.path.insert(0, str(Path(__file__).parent))
import test_batch_panel_p0 as base
import batch_output_cleanup as cleanup
from batch_retry import RETRY_FILE, set_pending

panel = base.panel
REAL_BUILD_COMMAND = panel.batch.build_local_command
REAL_PROJECT_ROOT = panel.batch.PROJECT_ROOT

WORKER = r'''
import json, sys, time
from pathlib import Path
from PIL import Image
book, mode = Path(sys.argv[1]), sys.argv[2]
result = book/'result'; result.mkdir(exist_ok=True)
mapping = {}
reused = 0
for source in book.glob('*.png'):
    target = result/source.name
    if mode == 'resume' and target.exists():
        reused += 1
    else:
        Image.new('RGB', (8, 8), 'blue').save(target)
    mapping[str(target)] = str(source)
if not (mode == 'missing_map' and book.name == 'b'):
    (result/'translation_map.json').write_text(json.dumps(mapping), encoding='utf-8')
if mode != 'no_receipt':
    skipped = len(mapping) if mode == 'skipped' else reused
    receipt = dict(event='book_done', book=str(book), error=None, interrupted=None,
                   success=len(mapping)-skipped, failed=0, skipped=skipped, total=len(mapping),
                   warnings=int(mode == 'warning' and book.name == 'b'),
                   warning_pages=[str(book/'001.png')] if mode in ('warning', 'pages_only') and book.name == 'b' else [])
    print('[LANE_EVENT] ' + json.dumps(receipt), flush=True)
print('saved', flush=True)
if mode == 'gate' and book.name == 'b':
    while not (book.parent/'release').exists(): time.sleep(.01)
if mode == 'failed' and book.name == 'b': sys.exit(7)
'''


class GuiCleanupTests(unittest.TestCase):
    pass


for name in ('setUpClass', 'beat', 'pump', 'tearDown', 'book', 'existing', 'launch', 'settled'):
    setattr(GuiCleanupTests, name, base.P0Tests.__dict__[name])


def setUp(self):
    base.P0Tests.setUp(self)
    self.worker.write_text(WORKER, encoding='utf-8')
    self.window.concurrent.setValue(2)


GuiCleanupTests.setUp = setUp


class Cases(GuiCleanupTests):
    def test_requeued_retry_accepts_prior_replacement_only_once(self):
        book = self.book('retry')
        self.existing(book)
        self.window.scan()
        outputs = self.window.jobs[0]['outputs']
        initial = panel.output_snapshot(outputs)
        Image.new('RGB', (15, 15), 'red').save(outputs[0])
        job = dict(total=2, retry_outputs=set(outputs), initial_snapshot=initial,
                   retry_baseline=initial, baseline=panel.output_snapshot(outputs), initial_valid=0,
                   lane_event=dict(event='book_done', total=2, success=1, skipped=1,
                                   warnings=0, warning_pages=[], failed=0, error=None))
        baseline = panel.validation_baseline(job, False)
        self.assertEqual(panel.validate_outputs(outputs, baseline)[0], 1)
        Image.new('RGB', (15, 15), 'blue').save(outputs[1])
        self.assertEqual(panel.validate_outputs(outputs, baseline)[0], 2)
        self.assertTrue(panel.Panel.cleanup_receipt_is_safe(job))
        self.assertEqual(panel.validate_outputs(outputs, panel.validation_baseline(job, True))[0], 1)
        Image.new('RGB', (22, 22), 'blue').save(outputs[0])
        self.assertFalse(panel.Panel.cleanup_receipt_is_safe(job))

    def test_requeued_worker_skips_all_only_after_verified_repairs(self):
        book = self.book('repaired')
        self.existing(book)
        outputs = tuple(sorted((book/'result').glob('*.png')))
        initial = panel.output_snapshot(outputs)
        job = dict(total=2, initial_valid=1, retry_outputs={outputs[1]},
                   initial_snapshot=initial, retry_baseline=initial, baseline=initial,
                   lane_event=dict(event='book_done', total=2, success=0, skipped=2,
                                   warnings=0, warning_pages=[], failed=0, error=None))
        self.assertFalse(panel.Panel.cleanup_receipt_is_safe(job))
        Image.new('RGB', (12, 12), 'blue').save(outputs[1])
        job['baseline'] = panel.output_snapshot(outputs)
        self.assertTrue(panel.Panel.cleanup_receipt_is_safe(job))
        Image.new('RGB', (16, 16), 'red').save(outputs[1])
        self.assertFalse(panel.Panel.cleanup_receipt_is_safe(job))

    def test_rescan_selects_only_warning_book_and_requires_fresh_output(self):
        a, b = self.book('a'), self.book('b')
        self.existing(a)
        self.existing(b)
        set_pending(b/'result', '002.png', True)
        self.window.scan()
        self.assertEqual([j['done'] for j in self.window.jobs], [2, 1])
        self.assertEqual(self.window.table.item(0, 0).checkState(), Qt.CheckState.Unchecked)
        self.assertEqual(self.window.table.item(1, 0).checkState(), Qt.CheckState.Checked)
        outputs = self.window.jobs[1]['outputs']
        retry = panel.retry_outputs(b, outputs)
        initial = panel.output_snapshot(outputs)
        job = dict(total=2, retry_outputs=retry, baseline=initial, initial_snapshot=initial,
                   initial_valid=1, lane_event=dict(event='book_done', total=2, success=1, skipped=1,
                                                    warnings=0, warning_pages=[], failed=0, error=None))
        baseline = panel.validation_baseline(job, False)
        self.assertEqual(panel.validate_outputs(outputs, baseline)[0], 1)
        Image.new('RGB', (12, 12), 'blue').save(outputs[1])
        self.assertEqual(panel.validate_outputs(outputs, baseline)[0], 2)
        self.assertTrue(panel.Panel.cleanup_receipt_is_safe(job))
        Image.new('RGB', (15, 15), 'blue').save(outputs[0])
        self.assertFalse(panel.Panel.cleanup_receipt_is_safe(job))

    @unittest.skipUnless(os.environ.get('MANGA_GUI_REAL_CLEANUP_TEST') == '1', 'Opt-in actual model acceptance')
    def test_real_models_three_books_copied_pages(self):
        self.real_models_acceptance(lane_books=12)

    @unittest.skipUnless(os.environ.get('MANGA_GUI_REAL_CLEANUP_TEST') == '1', 'Opt-in actual model acceptance')
    def test_real_models_non_lane_three_books_copied_pages(self):
        self.real_models_acceptance(lane_books=0)

    def real_models_acceptance(self, lane_books):
        import hashlib
        import time
        self.patches[2].stop()
        self.patches[3].stop()
        self.window.config.setText(str(REAL_PROJECT_ROOT/'examples/config.json'))
        self.window.advanced.update(lane_books=lane_books, lane_slots=0, intra_book_concurrent=True,
                                    use_subprocess=False)
        self.window.concurrent.setValue(3)
        self.window.cleanup_outputs.setChecked(True)
        source_maps = [p for p in Path('C:/Users/faker/Downloads/idm').rglob('translation_map.json')
                       if p.parent.name == 'result'][:3]
        self.assertEqual(len(source_maps), 3)
        digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
        sources = {}
        for index, mapping in enumerate(source_maps):
            book = self.root/f'copy-{index + 1}'
            book.mkdir()
            originals = sorted(p for p in mapping.parent.parent.iterdir()
                               if p.is_file() and p.suffix.casefold() in panel.batch.IMAGE_EXTENSIONS)[2:4]
            self.assertEqual(len(originals), 2)
            for original in originals:
                sources[original] = digest(original)
                shutil.copy2(original, book/original.name)
        logs = self.root/'validation-logs'; logs.mkdir()
        observations = []
        cleanup_function = panel.cleanup_completed_book

        def observed_cleanup(book, outputs):
            # Pure Python state only: no QWidget access from this worker thread.
            observations.append({
                'at': time.monotonic(), 'book': book.name,
                'all_processes_released': all(j.get('process') is None and j.get('guard') is None
                                              and j.get('cleanup') is None for j in self.window.run_jobs),
                'all_book_end_before_cleanup': all(j.get('end') and j['end'] <= time.monotonic()
                                                    for j in self.window.run_jobs),
            })
            expected = {p.name: digest(p) for p in (*outputs, book/'result/translation_map.json')}
            final = cleanup_function(book, outputs)
            self.assertEqual(expected, {p.name: digest(p) for p in book.iterdir()})
            return final

        with patch.object(panel.batch, 'make_log_path', side_effect=lambda _, index, name: logs/f'{index}-{name}.log'), \
             patch.object(panel, 'cleanup_completed_book', side_effect=observed_cleanup):
            self.window.scan()
            self.window.begin_translation()
            deadline = time.monotonic() + 180
            while self.window.ended is None and time.monotonic() < deadline:
                self.app.processEvents()
                if self.window.has_owned_processes() and self.window.archive_worker is None:
                    for job in self.window.run_jobs:
                        if job['status'] == '已完成':
                            self.assertTrue((job['book']/'result').is_dir())
                self.window.tick()
                time.sleep(.03)
            self.assertIsNotNone(self.window.ended, repr([(j['status'], j['tail'][-2000:]) for j in self.window.jobs]))
        self.assertEqual(len(observations), 3, self.window.completion_text)
        self.assertTrue(all(row['all_processes_released'] and row['all_book_end_before_cleanup'] for row in observations))
        self.assertTrue(all(j.get('archived') for j in self.window.run_jobs))
        self.assertEqual(sources, {p: digest(p) for p in sources})
        print(json.dumps({'real_model_acceptance': 'PASS', 'books': 3, 'pages': 6, 'lane_books': lane_books,
                          'cleanup_after_all_exits': observations,
                          'all_retained_sha256_equal': True, 'user_source_unchanged': True,
                          'completion': self.window.completion_text}, ensure_ascii=False))

    def test_default_off_and_remember_checkbox(self):
        self.assertFalse(self.window.cleanup_outputs.isChecked())
        self.window.cleanup_outputs.setChecked(True)
        second = panel.Panel()
        second.timer.stop()
        self.assertTrue(second.cleanup_outputs.isChecked())
        second.cleanup_outputs.setChecked(False)
        second.close()
        self.assertFalse(self.window.settings.value('cleanup_outputs', type=bool))

    def test_unchecked_does_not_clean(self):
        book = self.book()
        original = (book/'001.png').read_bytes()
        self.launch(); self.settled()
        self.assertTrue((book/'result').is_dir())
        self.assertEqual(original, (book/'001.png').read_bytes())
        self.assertFalse(self.window.archive_attempted)

    def test_multibook_waits_for_last_process_and_preserves_real_copy_bytes(self):
        a, b = self.book('a'), self.book('b')
        source = self.root/'source-copy'
        shutil.copytree(a, source)
        originals = {p.name: p.read_bytes() for p in a.iterdir()}
        self.window.cleanup_outputs.setChecked(True)
        self.mode = 'gate'
        self.window.scan()
        self.window.table.item(2, 0).setCheckState(Qt.CheckState.Unchecked)
        self.window.begin_translation()
        self.pump(lambda: self.window.jobs[0]['process'] is None and 'saved' in self.window.jobs[1]['tail'])
        self.assertTrue(self.window.has_owned_processes())
        self.assertEqual(self.window.jobs[1]['status'], '執行中')
        self.assertFalse(self.window.archive_attempted)
        self.assertIsNone(self.window.archive_worker)
        self.assertTrue((a/'result').is_dir())
        self.assertTrue((b/'result').is_dir())
        self.assertEqual(originals, {p.name: p.read_bytes() for p in source.iterdir()})
        expected = [{p.name: p.read_bytes() for p in (book/'result').iterdir()} for book in (a, b)]
        (self.root/'release').touch()
        self.settled()
        self.assertEqual(self.window.lifecycle, panel.Lifecycle.FINISHED)
        for book, retained in zip((a, b), expected):
            self.assertEqual(retained, {p.name: p.read_bytes() for p in book.iterdir()})
            self.assertTrue(all(p.is_file() for p in book.iterdir()))
        self.assertFalse((source/'result').exists())
        self.assertEqual(originals, {p.name: p.read_bytes() for p in source.iterdir()})
        self.assertIn('成功 2 本', self.window.completion_text)
        self.window.scan()
        self.assertTrue(self.window.jobs[0]['archived'])
        self.assertEqual(self.window.jobs[0]['outputs'][0].parent, a)
        self.window.apply_selection('all')
        self.assertEqual(self.window.table.item(0, 0).checkState(), Qt.CheckState.Unchecked)
        with patch.object(panel.QDesktopServices, 'openUrl') as opened:
            self.window.open_result_for(0)
            self.assertEqual(Path(opened.call_args[0][0].toLocalFile()), a)

    def test_cancelled_batch_never_cleans_even_completed_book(self):
        a, b = self.book('a'), self.book('b')
        self.window.cleanup_outputs.setChecked(True)
        self.launch('gate')
        self.pump(lambda: self.window.jobs[0]['process'] is None and 'saved' in self.window.jobs[1]['tail'])
        self.window.stop(); self.settled()
        self.assertFalse(self.window.archive_attempted)
        self.assertTrue((a/'result').is_dir())
        self.assertTrue((b/'result').is_dir())

    def test_partial_failure_cleans_only_successful_book(self):
        a, b = self.book('a'), self.book('b')
        self.window.cleanup_outputs.setChecked(True)
        self.launch('failed'); self.settled()
        self.assertFalse((a/'result').exists())
        self.assertTrue((b/'result').is_dir())
        self.assertIn('跳過 1 本', self.window.completion_text)

    def test_translation_warning_keeps_originals_for_review(self):
        a, b = self.book('a'), self.book('b')
        self.window.cleanup_outputs.setChecked(True)
        self.launch('gate')
        self.pump(lambda: self.window.jobs[0]['process'] is None and 'saved' in self.window.jobs[1]['tail'])
        self.window.jobs[0]['lane_event'] = {'warnings': 1}
        (self.root/'release').touch()
        self.settled()
        self.assertTrue((a/'result').is_dir())
        self.assertFalse((b/'result').exists())
        self.assertIn('跳過 1 本', self.window.completion_text)

    def test_non_lane_warning_receipt_preserves_originals_despite_successful_save(self):
        a, b = self.book('a'), self.book('b')
        original = (b/'001.png').read_bytes()
        self.window.cleanup_outputs.setChecked(True)
        self.launch('warning'); self.settled()
        self.assertEqual(self.window.advanced['lane_books'], 0)
        self.assertEqual(self.window.jobs[1]['status'], '已完成')
        self.assertEqual(self.window.jobs[1]['lane_event']['warnings'], 1)
        self.assertEqual(self.window.batch_metrics()['warnings'], 1)
        self.assertFalse((a/'result').exists())
        self.assertTrue((b/'result').is_dir())
        self.assertEqual(original, (b/'001.png').read_bytes())
        self.assertIn('跳過 1 本', self.window.completion_text)

    def test_warning_pages_override_zero_count_only_for_affected_book(self):
        a, b = self.book('a'), self.book('b')
        originals = {p.name: p.read_bytes() for p in b.iterdir()}
        self.window.cleanup_outputs.setChecked(True)
        self.launch('pages_only')
        self.settled()
        event = self.window.jobs[1]['lane_event']
        self.assertEqual(event['warnings'], 0)
        self.assertEqual(event['warning_pages'], [str(b/'001.png')])
        self.assertNotIn('成品清理跳過', self.window.jobs[1]['tail'])
        self.assertTrue((b/'result/translation_map.json').is_file())
        for name, data in originals.items():
            self.assertEqual((b/name).read_bytes(), data)
        self.assertFalse((a/'result').exists())
        self.assertTrue((a/'translation_map.json').is_file())

    def test_resume_and_prevalidated_selection_cleanup(self):
        partial, full = self.book('partial'), self.book('full')
        self.existing(partial, ('001.png',))
        self.existing(full)
        mapping = {str(p): str(full/p.name) for p in (full/'result').glob('*.png')}
        (full/'result/translation_map.json').write_text(json.dumps(mapping), encoding='utf-8')
        self.window.cleanup_outputs.setChecked(True)
        self.launch('resume')
        self.settled()
        self.assertEqual(self.window.archive_counts, (2, 0, 0))
        for book in (partial, full):
            self.assertFalse((book/'result').exists())
            self.assertTrue((book/'translation_map.json').exists())

    def test_existing_output_changed_in_cleanup_queue_keeps_originals(self):
        book = self.book()
        self.existing(book)
        outputs = tuple((book/'result').glob('*.png'))
        worker = panel.OutputCleanupWorker([(0, book, outputs, panel.output_snapshot(outputs))], None)
        Image.new('RGB', (12, 12), 'blue').save(outputs[0])
        with patch.object(panel, 'cleanup_completed_book') as cleanup_book:
            worker.run()
            cleanup_book.assert_not_called()
        self.assertIn('已變動', worker.results[0][2])

    def test_changed_or_unverified_reused_output_blocks_cleanup(self):
        book = self.book()
        self.existing(book)
        outputs = tuple((book/'result').glob('*.png'))
        job = dict(total=2, retry_outputs=set(), initial_valid=2, start=None, outputs=outputs,
                   completed_at_start=True, initial_snapshot=panel.output_snapshot(outputs))
        self.assertTrue(panel.Panel.cleanup_receipt_is_safe(job))
        Image.new('RGB', (15, 15), 'blue').save(outputs[0])
        self.assertFalse(panel.Panel.cleanup_receipt_is_safe(job))
        job.update(completed_at_start=False, initial_valid=1, lane_event=dict(
            event='book_done', total=2, success=1, skipped=1, warnings=0,
            warning_pages=[], failed=0, error=None))
        self.assertFalse(panel.Panel.cleanup_receipt_is_safe(job))
        del job['initial_snapshot'][outputs[1]]
        self.assertFalse(panel.Panel.cleanup_receipt_is_safe(job))

    def test_missing_or_skipped_receipt_never_authorizes_deletion(self):
        self.book()
        self.window.cleanup_outputs.setChecked(True)
        for mode in ('no_receipt', 'skipped'):
            with self.subTest(mode=mode):
                book = self.root/'book'
                if (book/'result').exists():
                    # Both passes use the same source; force a real worker launch.
                    for path in (book/'result').iterdir():
                        path.unlink()
                    (book/'result').rmdir()
                original = (book/'001.png').read_bytes()
                self.launch(mode); self.settled()
                self.assertTrue((book/'result').exists())
                self.assertEqual(original, (book/'001.png').read_bytes())
                self.assertIn('跳過 1 本', self.window.completion_text)

    def test_cleanup_receipt_requires_explicit_complete_counts(self):
        valid = dict(event='book_done', error=None, interrupted=None, success=2,
                     failed=0, skipped=0, total=2, warnings=0, warning_pages=[])
        self.assertTrue(panel.Panel.cleanup_receipt_is_safe({'total': 2, 'lane_event': valid}))
        variants = [None, {}, {k: v for k, v in valid.items() if k != 'warnings'},
                    {k: v for k, v in valid.items() if k != 'warning_pages'},
                    dict(valid, warnings=1), dict(valid, warning_pages=['001.png']),
                    dict(valid, warning_pages=None), dict(valid, warning_pages=''),
                    dict(valid, warning_pages={}), dict(valid, warning_pages=[None]),
                    dict(valid, warnings=False), dict(valid, warnings='0'), dict(valid, failed=1),
                    dict(valid, total=1), dict(valid, success=1, skipped=1),
                    dict(valid, error='failure'), dict(valid, interrupted='memory')]
        for event in variants:
            with self.subTest(event=event):
                self.assertFalse(panel.Panel.cleanup_receipt_is_safe({'total': 2, 'lane_event': event}))

    def test_cleanup_failure_is_visible_and_preserves_originals(self):
        a, b = self.book('a'), self.book('b')
        before = (b/'001.png').read_bytes()
        self.window.cleanup_outputs.setChecked(True)
        self.launch('missing_map'); self.settled()
        self.assertFalse((a/'result').exists())
        self.assertTrue((b/'result').is_dir())
        self.assertEqual(before, (b/'001.png').read_bytes())
        self.assertIsNotNone(self.window.jobs[1]['archive_error'])
        self.assertIn('失敗 1 本', self.window.completion_text)

    def test_cleanup_thread_blocks_restart_close_and_duplicate_dispatch(self):
        from threading import Event
        book = self.book()
        entered, release = Event(), Event()
        original = panel.cleanup_completed_book

        def held(*args):
            entered.set()
            if not release.wait(6):
                raise RuntimeError('test release timed out')
            return original(*args)

        self.window.cleanup_outputs.setChecked(True)
        with patch.object(panel, 'cleanup_completed_book', side_effect=held) as call:
            try:
                self.launch()
                self.pump(entered.is_set)
                self.assertEqual(self.window.lifecycle, panel.Lifecycle.ARCHIVING)
                self.assertIsNone(self.window.ended)
                self.assertFalse(self.window.can_edit_jobs())
                self.assertFalse(self.window.start_button.isEnabled())
                generation = self.window.run_generation
                self.window.begin_translation()
                self.window.complete_batch()
                self.window.stop()
                self.assertEqual(self.window.run_generation, generation)
                with patch.object(QMessageBox, 'information'):
                    self.assertFalse(self.window.close())
                self.assertTrue((book/'result').exists())
            finally:
                release.set()
                self.settled()
            self.assertEqual(call.call_count, 1)


def make_completed(root):
    book = root/'book'
    result = book/'result'
    result.mkdir(parents=True)
    Image.new('RGB', (8, 8), 'white').save(book/'001.png')
    Image.new('RGB', (8, 8), 'blue').save(result/'001.png')
    (result/'translation_map.json').write_text(json.dumps({str(result/'001.png'): str(book/'001.png')}))
    return book


class CleanupCoreTests(unittest.TestCase):
    def many_pages(self, root):
        book = make_completed(root)
        result = book/'result'
        pages = [result/f'{i:03}.png' for i in range(1, 10)]
        for page in pages[1:]:
            shutil.copy2(book/'001.png', book/page.name)
            shutil.copy2(pages[0], page)
        (result/'translation_map.json').write_text(json.dumps(
            {str(p): str(book/p.name) for p in pages}))
        return book, pages

    def test_parallel_validation_preserves_page_order_and_baseline(self):
        with tempfile.TemporaryDirectory() as temp:
            book, pages = self.many_pages(Path(temp))
            baseline = panel.output_snapshot([pages[4]])
            pages[1].write_bytes(b'broken')
            pages[7].unlink()
            valid, errors = panel.validate_outputs(iter(pages), baseline)
            self.assertEqual(valid, 6)
            self.assertEqual([e.split(':')[0] for e in errors], ['002.png', '005.png', '008.png'])
            self.assertIn('unchanged', errors[1])
            with self.assertRaises(ValueError):
                cleanup.cleanup_completed_book(book, pages)
            self.assertEqual(len(list(book.glob('*.png'))), 9)

    def test_parallel_staging_failure_never_promotes_outputs(self):
        copy = shutil.copy2
        for problem in ('permission', 'checksum', 'directory_change'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as temp:
                book, pages = self.many_pages(Path(temp))
                originals = {p.name: p.read_bytes() for p in book.glob('*.png')}
                results = {p.name: p.read_bytes() for p in (book/'result').iterdir()}

                def stage(src, dst):
                    if src == pages[4] and problem == 'permission':
                        raise PermissionError('access denied')
                    copy(src, dst)
                    if src == pages[4]:
                        if problem == 'checksum':
                            dst.write_bytes(b'corrupt')
                        elif problem == 'directory_change':
                            (book/'new.txt').write_text('external edit')

                with patch.object(cleanup.shutil, 'copy2', side_effect=stage), \
                     patch.object(cleanup.os, 'replace') as replace:
                    with self.assertRaisesRegex(ValueError, '復原現場'):
                        cleanup.cleanup_completed_book(book, pages)
                    replace.assert_not_called()
                self.assertEqual(originals, {p.name: p.read_bytes() for p in book.glob('*.png')})
                self.assertEqual(results, {p.name: p.read_bytes() for p in (book/'result').iterdir()})

    def test_parallel_root_checksum_failure_keeps_result_tree(self):
        with tempfile.TemporaryDirectory() as temp:
            book, pages = self.many_pages(Path(temp))
            results = {p.name: p.read_bytes() for p in (book/'result').iterdir()}
            replace = os.replace

            def corrupt(src, dst):
                replace(src, dst)
                if dst.name == pages[3].name:
                    dst.write_bytes(b'corrupt')

            with patch.object(cleanup.os, 'replace', side_effect=corrupt):
                with self.assertRaisesRegex(ValueError, '根目錄成品雜湊不同'):
                    cleanup.cleanup_completed_book(book, pages)
            self.assertEqual(results, {p.name: p.read_bytes() for p in (book/'result').iterdir()})
            self.assertTrue(cleanup.has_archive_record(book))

    def test_pending_or_invalid_retry_record_protects_originals(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            book = make_completed(Path(temp))
            source = (book/'001.png').read_bytes()
            for record in ('["001.png"]', 'bad JSON', '["../001.png"]', '[]', '{}'):
                (book/'result'/RETRY_FILE).write_text(record)
                with self.assertRaises(ValueError):
                    cleanup.cleanup_completed_book(book, (book/'result/001.png',))
                self.assertEqual((book/'001.png').read_bytes(), source)

    def test_intermediates_removed_and_converted_result_bytes_preserved(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            book = make_completed(Path(temp))
            (book/'result/001.png').unlink()
            target = book/'result/001.jpg'
            Image.new('RGB', (8, 8), 'blue').save(target)
            mapping = book/'result/translation_map.json'
            mapping.write_text(json.dumps({str(target): str(book/'001.png')}))
            (book/'work/nested').mkdir(parents=True)
            (book/'work/nested/mask.txt').write_text('remove')
            (book/'note.json').write_text('{}')
            expected = {target.name: target.read_bytes(), mapping.name: mapping.read_bytes()}
            cleanup.cleanup_completed_book(book, (target,))
            self.assertEqual(expected, {p.name: p.read_bytes() for p in book.iterdir()})

    def test_invalid_completion_evidence_never_deletes(self):
        import tempfile
        for problem in ('missing', 'corrupt', 'malformed', 'duplicate', 'wrong_source', 'extra_original'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as temp:
                book = make_completed(Path(temp))
                result, mapping = book/'result/001.png', book/'result/translation_map.json'
                if problem == 'missing':
                    result.unlink()
                elif problem == 'corrupt':
                    result.write_bytes(b'not an image')
                elif problem == 'malformed':
                    mapping.write_text('{')
                elif problem == 'duplicate':
                    mapping.write_text('{"same":"one","same":"two"}')
                elif problem == 'wrong_source':
                    mapping.write_text(json.dumps({str(result): 'C:/another-book/001.png'}))
                else:
                    Image.new('RGB', (8, 8)).save(book/'002.png')
                snapshot = lambda: {str(p.relative_to(book)): p.read_bytes() for p in book.rglob('*') if p.is_file()}
                before = snapshot()
                with self.assertRaises((ValueError, OSError)):
                    cleanup.cleanup_completed_book(book, (result,))
                self.assertEqual(before, snapshot())

    def test_filtered_or_added_results_are_not_silently_deleted(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            book = make_completed(Path(temp))
            before = (book/'001.png').read_bytes()
            Image.new('RGB', (8, 8)).save(book/'result/extra.png')
            with self.assertRaisesRegex(ValueError, '不完全一致'):
                cleanup.cleanup_completed_book(book, (book/'result/001.png',))
            self.assertEqual(before, (book/'001.png').read_bytes())

    def test_failed_staging_blocks_future_translation_without_losing_data(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            book = make_completed(Path(temp))
            original = (book/'001.png').read_bytes()
            result = (book/'result/001.png').read_bytes()
            with patch.object(cleanup.shutil, 'copy2', side_effect=OSError('disk full')):
                with self.assertRaisesRegex(ValueError, '復原現場'):
                    cleanup.cleanup_completed_book(book, (book/'result/001.png',))
            self.assertTrue(cleanup.has_archive_record(book))
            self.assertEqual(original, (book/'001.png').read_bytes())
            self.assertEqual(result, (book/'result/001.png').read_bytes())
            with self.assertRaises(ValueError):
                cleanup.archived_outputs(book)

    @unittest.skipUnless(os.name == 'nt', 'Windows junction')
    def test_junction_rejected(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            book = make_completed(root)
            outside = root/'outside'; outside.mkdir()
            protected = outside/'keep.txt'; protected.write_text('keep')
            link = book/'linked'
            subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(outside)], check=True, capture_output=True)
            try:
                with self.assertRaisesRegex(ValueError, 'junction'):
                    cleanup.cleanup_completed_book(book, (book/'result/001.png',))
                self.assertEqual(protected.read_text(), 'keep')
            finally:
                link.rmdir()
