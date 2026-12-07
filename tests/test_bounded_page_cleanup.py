"""Contract tests for bounded per-page cleanup deduplication."""
import asyncio
import gc
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

from manga_translator.inpainting.common import OfflineInpainter
from manga_translator.manga_translator import MangaTranslator


class _DummyInpainter(OfflineInpainter):
    async def _load(self, device: str):
        pass

    async def _unload(self):
        pass

    async def _infer(self, image, mask, config, inpainting_size=1024, verbose=False):
        return image


def test_offline_inpainter_cleanup_flushes_cuda_without_midpage_gc():
    inpainter = _DummyInpainter()
    with patch.object(gc, 'collect') as mock_gc, \
         patch('torch.cuda.is_available', return_value=True), \
         patch('torch.cuda.empty_cache') as mock_empty, \
         patch('torch.cuda.ipc_collect') as mock_ipc:
        inpainter._cleanup_memory()

    mock_gc.assert_not_called()
    mock_empty.assert_called_once()
    mock_ipc.assert_called_once()


def test_cleanup_gpu_memory_respects_gc_collect_flag():
    translator = object.__new__(MangaTranslator)
    translator.device = 'cuda:0'

    with patch.object(gc, 'collect') as mock_gc, \
         patch('torch.cuda.is_available', return_value=True), \
         patch('torch.cuda.empty_cache') as mock_empty, \
         patch('torch.cuda.ipc_collect') as mock_ipc, \
         patch('torch.cuda.synchronize') as mock_sync:
        translator._cleanup_gpu_memory(aggressive=True, gc_collect=False)

    mock_gc.assert_not_called()
    mock_empty.assert_called_once()
    mock_ipc.assert_called_once()
    mock_sync.assert_called_once()

    with patch.object(gc, 'collect') as mock_gc, \
         patch('torch.cuda.is_available', return_value=True), \
         patch('torch.cuda.empty_cache') as mock_empty, \
         patch('torch.cuda.ipc_collect') as mock_ipc, \
         patch('torch.cuda.synchronize') as mock_sync:
        translator._cleanup_gpu_memory(aggressive=True)

    mock_gc.assert_called_once()
    mock_empty.assert_called_once()
    mock_ipc.assert_called_once()
    mock_sync.assert_called_once()


def test_run_inpainting_clears_cuda_cache_without_midpage_gc():
    translator = object.__new__(MangaTranslator)
    translator.device = 'cuda:0'
    translator.verbose = False
    translator._model_usage_timestamps = {}
    translator._check_cancelled = MagicMock()
    translator._log_cuda_memory_snapshot = MagicMock()
    translator._get_cuda_memory_snapshot = MagicMock(return_value=None)
    calls = []
    translator._cleanup_gpu_memory = lambda aggressive=False, gc_collect=True: calls.append((aggressive, gc_collect))

    ctx = SimpleNamespace(
        img_rgb=np.zeros((8, 8, 3), dtype=np.uint8),
        mask=np.zeros((8, 8), dtype=np.uint8),
    )
    config = SimpleNamespace(
        inpainter=SimpleNamespace(inpainter='lama_large', inpainting_precision='fp32', inpainting_size=1024)
    )

    async def fake_dispatch(*args, **kwargs):
        return ctx.img_rgb

    with patch('manga_translator.manga_translator.dispatch_inpainting', side_effect=fake_dispatch):
        out = asyncio.run(translator._run_inpainting(config, ctx))

    assert out is ctx.img_rgb
    assert calls == [(True, False)]


def test_cleanup_context_memory_runs_gc_by_default_and_skips_when_requested():
    translator = object.__new__(MangaTranslator)
    calls = []
    translator._cleanup_gpu_memory = lambda aggressive=False, gc_collect=True: calls.append((aggressive, gc_collect))

    ctx1 = SimpleNamespace(img_rgb=np.zeros((4, 4, 3), dtype=np.uint8))
    translator._cleanup_context_memory(ctx1, keep_result=True)
    assert ctx1.img_rgb is None

    ctx2 = SimpleNamespace(img_rgb=np.zeros((4, 4, 3), dtype=np.uint8))
    translator._cleanup_context_memory(ctx2, keep_result=True, gc_collect=False)
    assert ctx2.img_rgb is None

    assert calls == [(False, True), (False, False)]
