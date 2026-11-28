import asyncio
import logging
from types import SimpleNamespace

import numpy as np
import torch

from manga_translator.config import OcrConfig
from manga_translator.ocr.model_48px import Model48pxOCR
from manga_translator.utils import Quadrilateral


def test_ocr_entry_passes_contiguous_nchw_to_beam_decoder():
    seen = []

    def infer(image, widths, **kwargs):
        assert image.is_contiguous()
        assert image.shape[:3] == (1, 3, 48)
        assert len(widths) == 1
        seen.append(image)
        return [(torch.tensor([0, 1]), 0.0, None, None, None, None)]

    ocr = Model48pxOCR.__new__(Model48pxOCR)
    ocr.use_gpu = False
    ocr.device = 'cpu'
    ocr.logger = logging.getLogger(__name__)
    ocr.model = SimpleNamespace(dictionary=['<S>', '</S>'], infer_beam_batch_tensor=infer)
    image = np.full((32, 64, 3), 127, dtype=np.uint8)
    region = Quadrilateral(np.array([[0, 0], [32, 0], [32, 16], [0, 16]]), '', 1.0)
    result = asyncio.run(ocr._infer(image, [region], OcrConfig(prob=0.1)))
    assert len(seen) == 1
    assert result == [region]
