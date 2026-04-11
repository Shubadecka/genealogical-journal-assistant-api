"""Convert any Pillow-decodable image bytes to JPEG."""

from io import BytesIO

from PIL import Image, UnidentifiedImageError
import pillow_heif

pillow_heif.register_heif_opener()

def rotate_jpeg_clockwise_quarters(data: bytes, quarters_clockwise: int, *, quality: int = 90) -> bytes:
    """Rotate JPEG *data* by *quarters_clockwise* × 90° clockwise (expand canvas).

    *quarters_clockwise* is any integer; it is reduced mod 4 (e.g. -1 = 270° CW).
    Returns *data* unchanged when the normalized quarter count is 0.

    Raises ``ValueError`` if *data* is not decodable as an image.
    """
    q = quarters_clockwise % 4
    if q < 0:
        q += 4
    if q == 0:
        return data
    degrees = q * 90
    try:
        img = Image.open(BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError) as e:
        raise ValueError(f"Cannot decode image: {e}")
    # PIL: positive angle = counter-clockwise; user wants clockwise
    img = img.rotate(-degrees, expand=True, resample=Image.Resampling.BICUBIC)
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def rotate_jpeg_relative_90(data: bytes, delta_clockwise_degrees: int, *, quality: int = 90) -> bytes:
    """Apply one relative rotation: *delta_clockwise_degrees* must be ±90 or ±180."""
    if delta_clockwise_degrees not in (90, -90, 180, -180):
        raise ValueError("delta_clockwise_degrees must be one of 90, -90, 180, -180")
    quarters = delta_clockwise_degrees // 90
    return rotate_jpeg_clockwise_quarters(data, quarters, quality=quality)


def apply_rotation_after_jpeg(jpeg_bytes: bytes, rotation_clockwise_degrees: int, *, quality: int = 90) -> bytes:
    """Apply absolute orientation correction 0|90|180|270° clockwise after JPEG encoding."""
    if rotation_clockwise_degrees not in (0, 90, 180, 270):
        raise ValueError("rotation_clockwise_degrees must be 0, 90, 180, or 270")
    if rotation_clockwise_degrees == 0:
        return jpeg_bytes
    return rotate_jpeg_clockwise_quarters(jpeg_bytes, rotation_clockwise_degrees // 90, quality=quality)


def convert_to_jpeg(data: bytes, quality: int = 90) -> tuple[bytes, bool]:
    """Decode *data* with Pillow and re-encode as JPEG.

    Returns ``(jpeg_bytes, was_already_jpeg)`` so callers can track
    whether conversion actually happened.

    Raises ``ValueError`` when *data* is not a recognised image format.
    """
    try:
        img = Image.open(BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError) as e:
        raise ValueError(f"Cannot decode image: {e}")

    was_jpeg = img.format == "JPEG"

    if img.mode in ("RGBA", "P", "LA", "PA"):
        background = Image.new("RGB", img.size, (255, 255, 255))
        background.paste(img, mask=img.convert("RGBA").split()[3])
        img = background
    elif img.mode != "RGB":
        img = img.convert("RGB")

    buf = BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue(), was_jpeg
