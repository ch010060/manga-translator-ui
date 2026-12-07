"""Contract tests for lazy-loaded model and translator registries."""
from manga_translator.colorization import COLORIZERS, get_colorizer
from manga_translator.config import Colorizer, Detector, Inpainter, Ocr, Translator, Upscaler
from manga_translator.detection import DETECTORS
from manga_translator.inpainting import INPAINTERS
from manga_translator.ocr import OCRS
from manga_translator.translators import TRANSLATORS
from manga_translator.upscaling import UPSCALERS


def test_all_lazy_registry_factories_resolve_to_classes():
    for registry in (DETECTORS, INPAINTERS, OCRS, TRANSLATORS, COLORIZERS, UPSCALERS):
        for key, entry in registry.items():
            cls = entry if isinstance(entry, type) else entry()
            assert isinstance(cls, type), f'{key} resolved to non-type {cls!r}'


def test_colorizer_enum_keys_present():
    assert Colorizer.mc2 in COLORIZERS
    assert Detector.default in DETECTORS
    assert Inpainter.lama_large in INPAINTERS
    assert Ocr.ocr48px in OCRS
    assert Translator.sakura in TRANSLATORS
    assert Upscaler.esrgan in UPSCALERS
    assert callable(get_colorizer)
