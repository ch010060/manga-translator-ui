"""Unit tests verifying LamaLargeInpainter prep/restore fast path preserves exact pixel output."""
import numpy as np

from manga_translator.inpainting.inpainting_lama_mpe import LamaLargeInpainter


def test_prepare_and_restore_large_output_matches_reference_blend():
    inp = object.__new__(LamaLargeInpainter)
    inp.logger = type('L', (), {'info': lambda *a, **kw: None})()

    rng = np.random.default_rng(42)
    image = rng.integers(0, 256, size=(96, 112, 3), dtype=np.uint8)
    inpainted_raw = rng.integers(0, 256, size=(128, 128, 3), dtype=np.uint8)
    mask = np.zeros((96, 112), dtype=np.uint8)
    mask[10:40, 20:70] = 255

    prep = inp._prepare_large_image(image, mask, inpainting_size=2048)
    out = inp._restore_large_output(inpainted_raw, prep)

    ref_mask = (mask > 0).astype(np.uint8)[:, :, None]
    ref = inpainted_raw[:96, :112, :] * ref_mask + image * (1 - ref_mask)
    assert np.array_equal(out, ref)
    assert out is not image
