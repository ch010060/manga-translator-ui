from manga_translator import rendering
from manga_translator.rendering import text_render


def test_rtl_cursor_is_not_text_width():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    assert app is not None
    assert text_render.get_string_width(16, "ק") > 0
    assert text_render.get_string_width(16, "ק啊啊啊啊！") > 40


def test_invalid_measurement_does_not_grow_font(monkeypatch):
    monkeypatch.setattr(rendering, "calc_box_from_font", lambda *a, **kw: (0, 0, 0))
    for horizontal in (True, False):
        assert 1 <= rendering.calc_font_from_box(92, 32, "ק啊啊啊啊！", horizontal) <= 16


def test_refuse_large_canvas_before_allocation(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("allocated unsafe canvas")
    monkeypatch.setattr(text_render.np, "zeros", unexpected)
    for size in [(14502, 41688), (32767, 1), (8192, 8192)]:
        assert text_render._text_canvas(*size) is None


def test_skipped_render_preserves_existing_warning(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from manga_translator import manga_translator as backend

    translator = Mock(verbose=False, _model_usage_timestamps={})
    translator._should_skip_inpainting_for_ai_renderer.return_value = False
    config = SimpleNamespace(render=SimpleNamespace(renderer="default", font_path="font"))
    ctx = SimpleNamespace(img_rgb=None, img_inpainted=None, image_name="203.jpg",
                          text_regions=[SimpleNamespace(render_warning=True), SimpleNamespace()],
                          translation_warning="fallback")
    monkeypatch.setattr(backend, "dispatch_rendering", AsyncMock(return_value="output"))
    result = asyncio.run(backend.MangaTranslator._run_text_rendering(translator, config, ctx))
    assert result == "output"
    assert ctx.translation_warning == "fallback / 1 个文字区域渲染失败"
