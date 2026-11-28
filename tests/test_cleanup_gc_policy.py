from unittest.mock import patch

import pytest

from manga_translator.manga_translator import MangaTranslator


@pytest.mark.parametrize('aggressive,generation', [(False, 0), (True, 2)])
def test_cleanup_reserves_full_gc_for_aggressive_boundaries(aggressive, generation):
    translator = MangaTranslator.__new__(MangaTranslator)
    translator.device = 'cpu'
    with patch('gc.collect') as collect:
        translator._cleanup_gpu_memory(aggressive=aggressive)
    collect.assert_called_once_with(generation)
