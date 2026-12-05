import numpy as np
import pytest
from PIL import Image

from manga_translator.utils.generic import load_image, dump_image, save_pil_image
from manga_translator.save import save_result
from manga_translator.utils import Context


@pytest.mark.parametrize('mode', ['LA', 'RGBA', 'P', 'RGB', 'RGB_tRNS', 'L_tRNS'])
def test_transparent_file_load_and_save(tmp_path, mode):
    if mode == 'LA':
        image = Image.new(mode, (16, 16), (0, 0))
    elif mode == 'RGBA':
        image = Image.new(mode, (16, 16), (0, 0, 0, 0))
    elif mode == 'P':
        image = Image.new(mode, (16, 16), 0)
        image.putpalette([0] * 768)
        image.info['transparency'] = 0
    elif mode.endswith('_tRNS'):
        image = Image.new(mode.split('_')[0], (16, 16), 0)
        image.info['transparency'] = (0, 0, 0) if mode.startswith('RGB') else 0
    else:
        image = Image.new(mode, (16, 16), 'black')
    source = tmp_path / f'{mode}.png'
    image.save(source)
    with Image.open(source) as loaded:
        rgb, alpha = load_image(loaded)
        assert np.all(rgb == (0 if mode == 'RGB' else 255))
        assert (alpha is not None) is (mode != 'RGB')
        output = dump_image(loaded, rgb, alpha)
        destination = tmp_path / f'{mode}-result.png'
        save_pil_image(output, str(destination), source_image=loaded)
        jpeg = tmp_path / f'{mode}-result.jpg'
        save_pil_image(loaded, str(jpeg), source_image=loaded)
    with Image.open(destination) as restored:
        if mode != 'RGB':
            assert restored.convert('RGBA').getpixel((0, 0))[3] == 0
    with Image.open(jpeg) as restored:
        assert restored.getpixel((0, 0)) == ((0, 0, 0) if mode == 'RGB' else (255, 255, 255))


def test_semitransparent_la_export_matches_white_composite(tmp_path):
    image = Image.new('LA', (16, 16), (0, 128))
    rgb, alpha = load_image(image)
    assert np.all(rgb == 127)
    assert np.all(np.asarray(alpha) == 128)
    ctx = Context()
    ctx.save_quality = 100
    output = tmp_path / 'export.jpg'
    save_result(image, str(output), ctx)
    with Image.open(output) as saved:
        assert saved.getpixel((0, 0)) == (127, 127, 127)
