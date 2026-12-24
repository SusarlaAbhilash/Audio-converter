from __future__ import annotations

from PIL import Image

from workers.gpu.imax_expansion import (
    compose_outpaint_canvas,
    standard_16x9_canvas,
    target_canvas_size,
)


def test_143_expansion_adds_vertical_scene_area():
    source = Image.new("RGB", (1024, 576), (25, 80, 145))
    canvas, mask, box = compose_outpaint_canvas(source, "1.43")
    assert canvas.size == target_canvas_size("1.43")
    assert canvas.height > box[3] - box[1]
    assert canvas.width == box[2] - box[0]
    assert mask.getpixel((canvas.width // 2, 2)) > 0
    assert mask.getpixel((canvas.width // 2, canvas.height // 2)) == 0


def test_190_expansion_adds_horizontal_scene_area():
    source = Image.new("RGB", (1024, 576), (25, 80, 145))
    canvas, mask, box = compose_outpaint_canvas(source, "1.90")
    assert canvas.size == target_canvas_size("1.90")
    assert canvas.width > box[2] - box[0]
    assert canvas.height == box[3] - box[1]
    assert mask.getpixel((2, canvas.height // 2)) > 0
    assert mask.getpixel((canvas.width // 2, canvas.height // 2)) == 0


def test_uploaded_image_is_fitted_to_16x9_without_stretching():
    portrait = Image.new("RGB", (700, 1000), (180, 40, 20))
    frame = standard_16x9_canvas(portrait)
    assert frame.size == (1024, 576)
    assert frame.getpixel((0, 0)) != (180, 40, 20)
    assert frame.getpixel((512, 288)) == (180, 40, 20)
