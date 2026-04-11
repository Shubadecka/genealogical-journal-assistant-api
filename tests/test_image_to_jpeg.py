"""Tests for app.utils.image_to_jpeg."""

import io

import pytest
from PIL import Image

from app.utils.image_to_jpeg import (
    apply_rotation_after_jpeg,
    convert_to_jpeg,
    rotate_jpeg_clockwise_quarters,
    rotate_jpeg_relative_90,
)


def _make_image_bytes(fmt: str, mode: str = "RGB", size: tuple[int, int] = (2, 2)) -> bytes:
    img = Image.new(mode, size, color=(128, 64, 32))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


class TestConvertToJpeg:
    def test_jpeg_passthrough(self):
        data = _make_image_bytes("JPEG")
        result, was_jpeg = convert_to_jpeg(data)
        assert was_jpeg is True
        img = Image.open(io.BytesIO(result))
        assert img.format == "JPEG"

    def test_png_rgb_converted(self):
        data = _make_image_bytes("PNG", mode="RGB")
        result, was_jpeg = convert_to_jpeg(data)
        assert was_jpeg is False
        img = Image.open(io.BytesIO(result))
        assert img.format == "JPEG"

    def test_png_rgba_composited_on_white(self):
        data = _make_image_bytes("PNG", mode="RGBA")
        result, was_jpeg = convert_to_jpeg(data)
        assert was_jpeg is False
        img = Image.open(io.BytesIO(result))
        assert img.format == "JPEG"
        assert img.mode == "RGB"

    def test_gif_first_frame(self):
        data = _make_image_bytes("GIF", mode="P")
        result, was_jpeg = convert_to_jpeg(data)
        assert was_jpeg is False
        img = Image.open(io.BytesIO(result))
        assert img.format == "JPEG"

    def test_webp_converted(self):
        data = _make_image_bytes("WEBP")
        result, was_jpeg = convert_to_jpeg(data)
        assert was_jpeg is False
        img = Image.open(io.BytesIO(result))
        assert img.format == "JPEG"

    def test_invalid_bytes_raises(self):
        with pytest.raises(ValueError, match="Cannot decode image"):
            convert_to_jpeg(b"not an image at all")

    def test_empty_bytes_raises(self):
        with pytest.raises(ValueError, match="Cannot decode image"):
            convert_to_jpeg(b"")

    def test_heic_available(self):
        """Verify pillow-heif registration by checking HEIF is in Pillow's open registry."""
        import pillow_heif  # noqa: F401
        assert "HEIF" in Image.registered_extensions().values() or hasattr(Image, "HEIF")


class TestRotateJpeg:
    def test_quarters_zero_returns_same_bytes(self):
        data = _make_image_bytes("JPEG")
        assert rotate_jpeg_clockwise_quarters(data, 0) == data

    def test_quarter_turn_swaps_dimensions(self):
        img = Image.new("RGB", (6, 2), color=(255, 0, 0))
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        data = buf.getvalue()
        out = rotate_jpeg_clockwise_quarters(data, 1)
        im2 = Image.open(io.BytesIO(out))
        assert im2.format == "JPEG"
        assert im2.size == (2, 6)

    def test_four_quarters_restores_dimensions(self):
        img = Image.new("RGB", (5, 3), color=(10, 20, 30))
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        data = buf.getvalue()
        out = data
        for _ in range(4):
            out = rotate_jpeg_clockwise_quarters(out, 1)
        im2 = Image.open(io.BytesIO(out))
        assert im2.size == (5, 3)

    def test_relative_m90_equals_one_ccw_quarter(self):
        data = _make_image_bytes("JPEG", size=(4, 2))
        a = rotate_jpeg_relative_90(data, -90)
        b = rotate_jpeg_clockwise_quarters(data, 3)
        assert Image.open(io.BytesIO(a)).size == Image.open(io.BytesIO(b)).size

    def test_apply_rotation_invalid_raises(self):
        data = _make_image_bytes("JPEG")
        with pytest.raises(ValueError, match="rotation_clockwise_degrees must be"):
            apply_rotation_after_jpeg(data, 45)

    def test_relative_invalid_raises(self):
        data = _make_image_bytes("JPEG")
        with pytest.raises(ValueError, match="delta_clockwise_degrees must be one of"):
            rotate_jpeg_relative_90(data, 30)
