from PIL import Image

from ..config import Colorizer
from .common import CommonColorizer, OfflineColorizer


def _get_mc2_class():
    from .manga_colorization_v2 import MangaColorizationV2
    return MangaColorizationV2


def _get_openai_colorizer_class():
    from .model_api_colorizer import OpenAIColorizer
    return OpenAIColorizer


def _get_gemini_colorizer_class():
    from .model_api_colorizer import GeminiColorizer
    return GeminiColorizer


COLORIZERS = {
    Colorizer.mc2: _get_mc2_class,
    Colorizer.openai_colorizer: _get_openai_colorizer_class,
    Colorizer.gemini_colorizer: _get_gemini_colorizer_class,
}
colorizer_cache = {}
NON_CACHED_COLORIZERS = {
    Colorizer.openai_colorizer,
    Colorizer.gemini_colorizer,
}

def get_colorizer(key: Colorizer, *args, **kwargs) -> CommonColorizer:
    if key not in COLORIZERS:
        raise ValueError(f'Could not find colorizer for: "{key}". Choose from the following: %s' % ','.join(COLORIZERS))
    cls = COLORIZERS[key]
    if not isinstance(cls, type):
        cls = cls()
    if key in NON_CACHED_COLORIZERS:
        return cls(*args, **kwargs)
    if not colorizer_cache.get(key):
        colorizer_cache[key] = cls(*args, **kwargs)
    return colorizer_cache[key]

async def prepare(key: Colorizer):
    upscaler = get_colorizer(key)
    if isinstance(upscaler, OfflineColorizer):
        await upscaler.download()

async def dispatch(key: Colorizer, device: str = 'cpu', **kwargs) -> Image.Image:
    colorizer = get_colorizer(key)
    if isinstance(colorizer, OfflineColorizer):
        await colorizer.load(device)
    return await colorizer.colorize(**kwargs)

async def unload(key: Colorizer):
    colorizer = colorizer_cache.pop(key, None)
    if isinstance(colorizer, OfflineColorizer):
        await colorizer.unload()
