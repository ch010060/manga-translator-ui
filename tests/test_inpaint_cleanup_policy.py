from unittest.mock import patch

import pytest

from manga_translator.inpainting.inpainting_lama_mpe import LamaLargeInpainter


@pytest.mark.parametrize('cuda', [False, True])
def test_inpaint_young_gc_preserves_cuda_cleanup(cuda):
    inpainter = LamaLargeInpainter.__new__(LamaLargeInpainter)
    with patch('gc.collect') as collect, \
         patch('torch.cuda.is_available', return_value=cuda), \
         patch('torch.cuda.empty_cache') as empty_cache, \
         patch('torch.cuda.ipc_collect') as ipc_collect:
        inpainter._cleanup_memory()
    collect.assert_called_once_with(0)
    assert empty_cache.call_count == int(cuda)
    assert ipc_collect.call_count == int(cuda)
