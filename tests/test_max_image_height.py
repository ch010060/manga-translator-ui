import io

import pytest
from PIL import Image

from manga_translator.utils.generic import open_pil_image


@pytest.mark.parametrize('size,limit,expected', [
    ((60, 4000), 3000, (45, 3000)),
    ((60, 3000), 3000, (60, 3000)),
    ((60, 2000), 3000, (60, 2000)),
    ((60, 4000), 0, (60, 4000)),
])
def test_image_height_limit_preserves_aspect_ratio(size, limit, expected, tmp_path):
    path = tmp_path / 'source.png'
    Image.new('RGB', size, (12, 34, 56)).save(path)
    original = path.read_bytes()
    with open_pil_image(path, eager=True, max_height=limit) as image:
        assert image.size == expected
        assert image.getpixel((0, 0)) == (12, 34, 56)
    assert path.read_bytes() == original


def test_height_limit_is_applied_after_exif_orientation():
    stream = io.BytesIO()
    image = Image.new('RGB', (4000, 60))
    exif = image.getexif()
    exif[274] = 6
    image.save(stream, format='JPEG', exif=exif)
    stream.seek(0)
    with open_pil_image(stream, eager=True, max_height=3000) as result:
        assert result.size == (45, 3000)
