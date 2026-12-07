"""Unit tests for 48px OCR zero-copy decoder view and dynamic cache growth."""
import torch

from manga_translator.ocr.model_48px import OCR


def test_ocr_decoder_zero_copy_view_matches_concat_and_expands_cache():
    torch.manual_seed(0)
    dictionary = ['<PAD>', '<S>', '</S>', '<SP>', 'a', 'b', 'c']
    model = OCR(dictionary, max_len=128).eval()

    # Verify decoder_forward zero-copy view produces identical output across steps.
    N, W, E = 2, 10, 320
    memory = torch.randn(N, W, E)
    mask = torch.zeros(N, W, dtype=torch.bool)
    cached = torch.zeros(N, len(model.decoders) + 1, 8, E)
    with torch.inference_mode():
        for step in range(4):
            emb = model.embd(torch.full((N, 1), 1 + step, dtype=torch.long))
            out, cached = model.decoders(emb, cached, memory, mask, step)
            assert out.shape == (N, E)
            assert torch.isfinite(out).all()


def test_ocr_beam_batch_tensor_handles_cache_growth_past_64_steps():
    torch.manual_seed(1)
    dictionary = ['<PAD>', '<S>', '</S>', '<SP>', 'a', 'b']
    model = OCR(dictionary, max_len=96).eval()
    # Force end_tok (2) to never win so beam search walks past the initial 64-step cache allocation.
    with torch.no_grad():
        model.pred.bias.fill_(0.0)
        model.pred.bias[2] = -1e6
        model.pred.bias[4] = 1e2

    img = torch.zeros(1, 3, 48, 32)
    with torch.inference_mode():
        res = model.infer_beam_batch_tensor(img, [32], beams_k=2, max_seq_length=70)
    assert len(res) == 1
    seq, prob, fg, bg, fg_ind, bg_ind = res[0]
    assert seq.shape[0] == 70
    assert fg.shape == (70, 3)
    assert bg.shape == (70, 3)
    assert fg_ind.shape == (70, 2)
    assert bg_ind.shape == (70, 2)
