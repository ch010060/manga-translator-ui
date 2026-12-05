from __future__ import annotations

from PIL import Image


def pil_image_has_alpha(image: Image.Image) -> bool:
    """Return whether a PIL image carries usable alpha, including nonstandard modes."""
    if image.mode in {"P", "RGB", "L"}:
        return "transparency" in image.info

    return any(band.upper() == "A" for band in image.getbands())


def normalize_rgb_image(
    image: Image.Image,
    background_color: tuple[int, int, int] = (255, 255, 255),
) -> Image.Image:
    """Return an RGB image, compositing any alpha channel over a solid background."""
    if pil_image_has_alpha(image):
        rgba_image = image.convert("RGBA")
        background = Image.new("RGB", rgba_image.size, background_color)
        background.paste(rgba_image, mask=rgba_image.getchannel("A"))
        return background

    return image if image.mode == "RGB" else image.convert("RGB")
