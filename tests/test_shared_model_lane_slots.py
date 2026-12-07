"""Unit and GUI scheduling tests for shared-model multi-slot book lanes."""
import asyncio
import io
import json
import os
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from manga_translator.mode import local
from manga_translator.utils.inference import ModelWrapper

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_batch_panel_p0 as base

panel = base.panel


class _CountingModel(ModelWrapper):
    _MODEL_SUB_DIR = 'test'
    _MODEL_MAPPING = {}

    def __init__(self):
        super().__init__()
        self.load_calls = 0
        self.active_infers = 0
        self.max_active_infers = 0
        self._guard = threading.Lock()

    def is_downloaded(self) -> bool:
        return True

    async def _load(self, device: str):
        time.sleep(0.05)
        self.load_calls += 1

    async def _unload(self):
        pass

    async def _infer(self, value):
        with self._guard:
            self.active_infers += 1
            self.max_active_infers = max(self.max_active_infers, self.active_infers)
        time.sleep(0.03)
        with self._guard:
            self.active_infers -= 1
        return value * 2


class SharedModelLockTests(unittest.TestCase):
    def test_concurrent_load_runs_once_and_infer_never_overlaps(self):
        model = _CountingModel()
        barrier = threading.Barrier(2)
        results = []

        def worker(val):
            barrier.wait()
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(model.load('cpu'))
                out = loop.run_until_complete(model.infer(val))
                results.append(out)
            finally:
                loop.close()

        threads = [threading.Thread(target=worker, args=(i,)) for i in (3, 7)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(model.load_calls, 1)
        self.assertEqual(model.max_active_infers, 1)
        self.assertEqual(sorted(results), [6, 14])

    def test_distinct_models_can_infer_concurrently(self):
        m1, m2 = _CountingModel(), _CountingModel()
        m1._loaded = m2._loaded = True
        entered = threading.Barrier(2)

        async def _slow_infer(value):
            entered.wait(timeout=1.0)
            return value + 1

        m1._infer = _slow_infer
        m2._infer = _slow_infer
        results = []

        def worker(model, val):
            loop = asyncio.new_event_loop()
            try:
                results.append(loop.run_until_complete(model.infer(val)))
            finally:
                loop.close()

        t1 = threading.Thread(target=worker, args=(m1, 10))
        t2 = threading.Thread(target=worker, args=(m2, 20))
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        self.assertEqual(sorted(results), [11, 21])


class MultiSlotBookLaneTests(unittest.TestCase):
    def test_two_slots_run_concurrently_with_isolated_translators_and_stdin_refill(self):
        created = []
        created_lock = threading.Lock()
        active = [0]
        max_active = [0]
        overlap_event = threading.Event()

        class FakeTranslator:
            def __init__(self):
                self.ended = 0
                with created_lock:
                    created.append(self)

            def end_book(self):
                self.ended += 1

        async def fake_translate(paths, out, cfg, verbose=False, overwrite=False, args=None,
                                 translator=None, cancel_check=None):
            with created_lock:
                active[0] += 1
                max_active[0] = max(max_active[0], active[0])
                if active[0] >= 2:
                    overlap_event.set()
            # Give the sibling slot a brief window to overlap on the first two books.
            overlap_event.wait(timeout=0.5)
            await asyncio.sleep(0.02)
            try:
                if paths[0] == 'B':
                    raise RuntimeError('book B failed')
                translator = translator or FakeTranslator()
                return {'success': 1, 'failed': 0, 'skipped': 0, 'total': 1, 'translator': translator}
            finally:
                with created_lock:
                    active[0] -= 1

        args = types.SimpleNamespace(
            input=['A', 'B'],
            output=None,
            book_lane_stdin=True,
            book_lane_slots=2,
            memory_percent=0,
            memory_limit=0,
        )
        stdin_payload = ''.join(json.dumps(name) + '\n' for name in ('C', 'D', 'E'))
        with mock.patch.object(local, 'translate_files', fake_translate), \
             mock.patch('sys.stdin', io.StringIO(stdin_payload)), \
             mock.patch('builtins.print') as printed:
            failed = asyncio.run(local.run_book_lane(args, config_service=None))

        self.assertEqual(max_active[0], 2)
        self.assertEqual(len(created), 2)
        self.assertEqual(failed, 1)
        events = [
            json.loads(c.args[0][len(local.LANE_EVENT_PREFIX):])
            for c in printed.call_args_list
            if c.args and str(c.args[0]).startswith(local.LANE_EVENT_PREFIX)
        ]
        self.assertEqual(len(events), 5)
        by_name = {Path(e['book']).name: e for e in events}
        self.assertEqual(set(by_name), {'A', 'B', 'C', 'D', 'E'})
        self.assertIsNotNone(by_name['B']['error'])
        for ok_name in ('A', 'C', 'D', 'E'):
            self.assertIsNone(by_name[ok_name]['error'])
        self.assertGreaterEqual(sum(t.ended for t in created), 4)

    def test_two_slots_memory_limit_interrupts_and_exits_without_hanging(self):
        triggered = threading.Event()

        def over():
            return 'system memory 96.0% > 95' if triggered.is_set() else None

        async def fake_translate(paths, out, cfg, verbose=False, overwrite=False, args=None,
                                 translator=None, cancel_check=None):
            if paths[0] == 'B':
                triggered.set()
            for _ in range(20):
                if cancel_check and cancel_check():
                    raise asyncio.CancelledError('memory limit')
                await asyncio.sleep(0.01)
            return {'success': 1, 'failed': 0, 'skipped': 0, 'total': 1, 'translator': mock.Mock()}

        args = types.SimpleNamespace(
            input=['A', 'B', 'C', 'D'],
            output=None,
            book_lane_stdin=False,
            book_lane_slots=2,
            memory_percent=95,
            memory_limit=0,
        )
        with mock.patch.object(local, 'translate_files', fake_translate), \
             mock.patch.object(local, 'memory_guard', lambda *a: over), \
             mock.patch('builtins.print') as printed:
            result = asyncio.run(local.run_book_lane(args, config_service=None))

        self.assertEqual(result, local.LANE_MEMORY_EXIT)
        events = [
            json.loads(c.args[0][len(local.LANE_EVENT_PREFIX):])
            for c in printed.call_args_list
            if c.args and str(c.args[0]).startswith(local.LANE_EVENT_PREFIX)
        ]
        self.assertEqual(events[-1]['event'], 'lane_exit')
        self.assertEqual(events[-1]['reason'], 'memory')
        done_events = [e for e in events if e['event'] == 'book_done']
        self.assertTrue(any(e.get('interrupted') == 'memory' for e in done_events))
        remaining = {Path(p).name for p in events[-1]['remaining']}
        self.assertTrue({'C', 'D'}.issubset(remaining))


MULTI_SLOT_WORKER = r'''
import json, os, queue, sys, threading, time
from pathlib import Path
from PIL import Image

args = sys.argv[1:]
slots = int(args[args.index('--book-lane-slots') + 1]) if '--book-lane-slots' in args else 1
books = []
for a in args[args.index('-i') + 1:]:
    if a.startswith('--'):
        break
    books.append(Path(os.path.abspath(a)))
root = books[0].parent
launch_path = root / f'launch-{time.time_ns()}-{os.getpid()}.json'
rec_lock = threading.Lock()
record = {'books': [b.name for b in books], 'slots': slots, 'lane': '--book-lane' in args}
launch_path.write_text(json.dumps(record))

q = queue.Queue()
for b in books:
    q.put(b)

if '--book-lane-stdin' in args:
    def reader():
        for line in sys.stdin:
            book = Path(json.loads(line))
            with rec_lock:
                record['books'].append(book.name)
                launch_path.write_text(json.dumps(record))
            q.put(book)
        for _ in range(slots):
            q.put(None)
    threading.Thread(target=reader, daemon=True).start()
else:
    for _ in range(slots):
        q.put(None)

emit_lock = threading.Lock()

def worker():
    while True:
        book = q.get()
        if book is None:
            break
        time.sleep(0.05)
        res = book / 'result'
        res.mkdir(exist_ok=True)
        for s in sorted(book.glob('*.png')):
            Image.new('RGB', (8, 8), (1, 2, 3)).save(res / s.name)
        ev = {'event': 'book_done', 'book': str(book), 'error': None,
              'success': 2, 'failed': 0, 'skipped': 0, 'total': 2}
        with emit_lock:
            print('[LANE_EVENT] ' + json.dumps(ev), flush=True)

threads = [threading.Thread(target=worker) for _ in range(slots)]
for t in threads:
    t.start()
for t in threads:
    t.join()
'''


class MultiSlotGuiSchedulingTests(unittest.TestCase):
    def setUp(self):
        base.P0Tests.__dict__['setUp'](self)
        self.patches[3].stop()
        self.lane_worker = self.root / 'multi_slot_worker.py'
        self.lane_worker.write_text(MULTI_SLOT_WORKER, encoding='utf-8')
        self.patches[3] = mock.patch.object(
            panel.batch,
            'build_local_command',
            side_effect=lambda py, book, options: [
                sys.executable, '-u', str(self.lane_worker), '-i', str(book), '--subprocess'
            ],
        )
        self.patches[3].start()

    def launches(self):
        return [json.loads(path.read_text()) for path in sorted(self.root.glob('launch-*.json'))]

    def start_slots(self, books, concurrency=2, lane_books=8, lane_slots=2):
        for name in books:
            self.book(name)
        self.window.advanced['lane_books'] = lane_books
        self.window.advanced['lane_slots'] = lane_slots
        self.window.concurrent.setValue(concurrency)
        self.launch('normal', False)
        return {j['book'].name: j for j in self.window.jobs}

    def test_two_books_use_one_process_with_two_slots(self):
        jobs = self.start_slots(['a', 'b'], concurrency=2, lane_books=8, lane_slots=2)
        leaders = [j for j in jobs.values() if j['process'] is not None and j['lane'][0] is j]
        self.assertEqual(len(leaders), 1)
        self.assertEqual(len(leaders[0]['lane']), 2)
        self.assertTrue(all(not j['lane_waiting'] for j in jobs.values()))
        self.settled()
        self.assertEqual({n: j['status'] for n, j in jobs.items()}, {'a': '已完成', 'b': '已完成'})
        self.assertEqual(len(self.launches()), 1)
        self.assertEqual(self.launches()[0]['slots'], 2)

    def test_lane_events_tolerates_trailing_merged_stderr_on_same_line(self):
        book_a = self.book('a')
        job = dict(book=book_a, outputs=[], lane_event=None, lane_waiting=False, event_buf='',
                   tail='', dynamic_lane=False)
        job['lane'] = [job]
        self.window.options = panel.batch.BatchOptions(force=False)
        payload = json.dumps({'event': 'book_done', 'book': str(book_a), 'error': None,
                              'success': 2, 'failed': 0, 'skipped': 0, 'total': 2})
        merged_line = f'prefix [LANE_EVENT] {payload}[manga_translator] [检测+OCR] 线程完成 (2/2)\n'
        self.window.lane_events(job, merged_line)
        self.assertIsNotNone(job['lane_event'])
        self.assertEqual(job['lane_event']['book'], str(book_a))

    def test_six_books_use_two_processes_two_slots_and_dynamic_refill(self):
        names = ['a', 'b', 'c', 'd', 'e', 'f']
        jobs = self.start_slots(names, concurrency=2, lane_books=8, lane_slots=2)
        leaders = [j for j in jobs.values() if j['process'] is not None and j['lane'][0] is j]
        self.assertEqual(len(leaders), 2)
        self.assertEqual([len(l['lane']) for l in leaders], [2, 2])
        self.assertEqual(self.window.batch_metrics()['running'], 4)
        self.settled()
        self.assertEqual({n: j['status'] for n, j in jobs.items()}, dict.fromkeys(names, '已完成'))
        self.assertEqual(len(self.launches()), 2)
        self.assertEqual(sorted(b for l in self.launches() for b in l['books']), names)

    def test_auto_strategy_uses_isolated_single_slot_for_three_books(self):
        names = ['a', 'b', 'c']
        jobs = self.start_slots(names, concurrency=3, lane_books=12, lane_slots=0)
        leaders = [j for j in jobs.values() if j['process'] is not None and j['lane'][0] is j]
        self.assertEqual(len(leaders), 3)
        self.assertEqual([len(l['lane']) for l in leaders], [1, 1, 1])
        self.assertEqual((self.window.run_process_limit, self.window.run_lane_slots), (3, 1))
        self.settled()
        self.assertEqual({n: j['status'] for n, j in jobs.items()}, dict.fromkeys(names, '已完成'))
        self.assertEqual(len(self.launches()), 3)
        self.assertTrue(all(l['slots'] == 1 for l in self.launches()))

    def test_auto_strategy_uses_two_by_two_for_four_and_five_and_three_by_two_for_six_plus(self):
        cases = (
            (4, 2, 2, 4),
            (5, 2, 2, 4),
            (6, 3, 2, 6),
            (7, 3, 2, 6),
            (13, 3, 2, 6),
        )
        for count, exp_procs, exp_slots, exp_running in cases:
            with self.subTest(books=count):
                names = [f'b_{count}_{i:02d}' for i in range(count)]
                for p in list(self.root.iterdir()):
                    if p.is_dir():
                        import shutil
                        shutil.rmtree(p)
                    elif p.name.startswith('launch-'):
                        p.unlink()
                jobs = self.start_slots(names, concurrency=3, lane_books=12, lane_slots=0)
                leaders = [j for j in jobs.values() if j['process'] is not None and j['lane'][0] is j]
                self.assertEqual(len(leaders), exp_procs)
                self.assertEqual([len(l['lane']) for l in leaders], [exp_slots] * exp_procs)
                self.assertEqual((self.window.run_process_limit, self.window.run_lane_slots), (exp_procs, exp_slots))
                self.assertEqual(self.window.batch_metrics()['running'], exp_running)
                self.settled()
                self.assertEqual({n: j['status'] for n, j in jobs.items()}, dict.fromkeys(names, '已完成'))
                self.assertEqual(len(self.launches()), exp_procs)
                self.assertTrue(all(l['slots'] == exp_slots for l in self.launches()))
                self.assertEqual(sorted(b for l in self.launches() for b in l['books']), sorted(names))

    def test_auto_strategy_ignores_already_completed_books_when_choosing_plan(self):
        from PIL import Image
        for name in ('done1', 'done2', 'todo1', 'todo2', 'todo3'):
            b = self.book(name)
            if name.startswith('done'):
                res = b / 'result'
                res.mkdir(exist_ok=True)
                for src in b.glob('*.png'):
                    Image.new('RGB', (8, 8), (9, 9, 9)).save(res / src.name)
        self.window.advanced['lane_books'] = 12
        self.window.advanced['lane_slots'] = 0
        self.window.concurrent.setValue(3)
        self.window.root.setText(str(self.root))
        self.window.config.setText(str(self.config))
        self.window.force.setChecked(False)
        self.window.scan()
        # Select all 5 (2 already done + 3 pending) -> only 3 pending => 3x1 isolated plan
        from PyQt6.QtCore import Qt
        for row in range(len(self.window.jobs)):
            self.window.table.item(row, 0).setCheckState(Qt.CheckState.Checked)
        self.window.begin_translation()
        self.assertEqual((self.window.run_process_limit, self.window.run_lane_slots), (3, 1))
        self.settled()
        self.assertEqual(len(self.launches()), 3)


for _name in ('setUpClass', 'beat', 'pump', 'tearDown', 'book', 'launch', 'settled'):
    setattr(MultiSlotGuiSchedulingTests, _name, base.P0Tests.__dict__[_name])


if __name__ == '__main__':
    unittest.main()
