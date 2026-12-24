from __future__ import annotations

from PIL import Image

from workers.gpu.imax_expansion import (
    compose_outpaint_canvas,
    compose_standard_16x9_canvas,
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


def test_non_16x9_upload_preserves_image_and_masks_only_canvas_bands():
    portrait = Image.new("RGB", (700, 1000), (180, 40, 20))
    canvas, mask, source_box = compose_standard_16x9_canvas(portrait)
    assert canvas.size == (1024, 576)
    assert source_box[2] - source_box[0] < canvas.width
    assert mask.getpixel((0, 288)) > 0
    assert mask.getpixel((512, 288)) == 0
    assert canvas.getpixel((512, 288)) == (180, 40, 20)


def test_standard_upload_without_bars_has_empty_fill_mask():
    widescreen = Image.new("RGB", (1920, 1080), (30, 90, 150))
    canvas, mask, box = compose_standard_16x9_canvas(widescreen)
    assert canvas.size == (1024, 576)
    assert box == (0, 0, 1024, 576)
    assert mask.getbbox() is None


def test_239_cinemascope_expansion_adds_horizontal_scene_area_and_preserves_source():
    source = Image.new("RGB", (1024, 576), (25, 80, 145))
    canvas, mask, box = compose_outpaint_canvas(source, "2.39")
    assert canvas.size == target_canvas_size("2.39")
    assert canvas.width > box[2] - box[0]
    assert canvas.height == box[3] - box[1]
    assert abs((canvas.width / canvas.height) - 2.39) < 0.01
    assert mask.getpixel((2, canvas.height // 2)) > 0
    assert mask.getpixel((canvas.width - 3, canvas.height // 2)) > 0
    assert mask.getpixel((canvas.width // 2, canvas.height // 2)) == 0
    assert canvas.crop(box).tobytes() == source.tobytes()
