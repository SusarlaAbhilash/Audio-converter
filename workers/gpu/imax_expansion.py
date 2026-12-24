"""Generate a standard 16:9 scene frame and a true outpainted cinema expansion.

The 16:9 source frame is retained as its own image asset. For 1.43:1 the
inpainting model extends the scene above and below; for 1.90:1 it extends the
scene to the left and right. The original source region is not stretched.
"""
from __future__ import annotations

import gc
import os
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageOps

MODEL_ID = os.environ.get(
    "STUDIOVOICE_IMAX_OUTPAINT_MODEL",
    "diffusers/stable-diffusion-xl-1.0-inpainting-0.1",
)
STANDARD_SIZE = (1024, 576)


def target_canvas_size(aspect_ratio: str) -> tuple[int, int]:
    """Return model-friendly (width, height) dimensions close to the requested ratio."""
    if aspect_ratio == "1.43":
        return 1008, 704
    if aspect_ratio == "1.90":
        return 1096, 576
    if aspect_ratio == "2.39":
        return 1376, 576
    raise ValueError("Expanded scene frames support 1.43:1, 1.90:1 or 2.39:1.")


def standard_16x9_canvas(source: Image.Image | None = None) -> Image.Image:
    """Preserve the full uploaded source in a 16:9 frame without stretching/cropping."""
    if source is None:
        return Image.new("RGB", STANDARD_SIZE, (34, 43, 52))
    source = source.convert("RGB")
    contained = ImageOps.contain(source, STANDARD_SIZE, method=Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", STANDARD_SIZE, (18, 23, 29))
    left = (STANDARD_SIZE[0] - contained.width) // 2
    top = (STANDARD_SIZE[1] - contained.height) // 2
    canvas.paste(contained, (left, top))
    return canvas


def compose_standard_16x9_canvas(
    source: Image.Image,
) -> tuple[Image.Image, Image.Image, tuple[int, int, int, int]]:
    """Fit the complete upload into 16:9 and mask only the unused canvas bands.

    The source picture is not cropped or stretched. Empty canvas bands can be
    generatively filled so portrait or ultra-wide uploads do not leave bars.
    """
    source = source.convert("RGB")
    contained = ImageOps.contain(source, STANDARD_SIZE, method=Image.Resampling.LANCZOS)
    left = (STANDARD_SIZE[0] - contained.width) // 2
    top = (STANDARD_SIZE[1] - contained.height) // 2
    box = (left, top, left + contained.width, top + contained.height)
    canvas = Image.new("RGB", STANDARD_SIZE, (18, 23, 29))
    canvas.paste(contained, (left, top))
    mask = Image.new("L", STANDARD_SIZE, 255)
    ImageDraw.Draw(mask).rectangle(box, fill=0)
    # Keep a small unmasked overlap to protect the exact source pixels.
    overlap = 8
    protected_box = (
        max(0, box[0] - overlap), max(0, box[1] - overlap),
        min(STANDARD_SIZE[0], box[2] + overlap),
        min(STANDARD_SIZE[1], box[3] + overlap),
    )
    ImageDraw.Draw(mask).rectangle(protected_box, fill=0)
    return canvas, mask.filter(ImageFilter.GaussianBlur(radius=2)), box


def compose_outpaint_canvas(
    standard_frame: Image.Image,
    aspect_ratio: str,
) -> tuple[Image.Image, Image.Image, tuple[int, int, int, int]]:
    """Place the untouched 16:9 composition in a larger canvas and mask only new areas."""
    target_width, target_height = target_canvas_size(aspect_ratio)
    standard = standard_frame.convert("RGB")
    source_ratio = standard.width / standard.height
    target_ratio = target_width / target_height

    if target_ratio < source_ratio:
        fitted_width = target_width
        fitted_height = int(round(fitted_width / source_ratio))
    else:
        fitted_height = target_height
        fitted_width = int(round(fitted_height * source_ratio))

    fitted = standard.resize((fitted_width, fitted_height), Image.Resampling.LANCZOS)
    left = (target_width - fitted_width) // 2
    top = (target_height - fitted_height) // 2
    box = (left, top, left + fitted_width, top + fitted_height)

    canvas = Image.new("RGB", (target_width, target_height), (24, 30, 36))
    canvas.paste(fitted, (left, top))
    mask = Image.new("L", (target_width, target_height), 255)
    ImageDraw.Draw(mask).rectangle(box, fill=0)

    overlap = 20
    expanded_box = (
        max(0, box[0] - overlap),
        max(0, box[1] - overlap),
        min(target_width, box[2] + overlap),
        min(target_height, box[3] + overlap),
    )
    ImageDraw.Draw(mask).rectangle(expanded_box, fill=0)
    mask = mask.filter(ImageFilter.GaussianBlur(radius=3))
    return canvas, mask, box


def _load_pipeline():
    import torch
    from diffusers import StableDiffusionXLInpaintPipeline

    token = os.environ.get("HF_TOKEN") or None
    kwargs: dict[str, Any] = {
        "torch_dtype": torch.float16,
        "use_safetensors": True,
        "token": token,
    }
    try:
        pipeline = StableDiffusionXLInpaintPipeline.from_pretrained(
            MODEL_ID, variant="fp16", **kwargs
        )
    except (OSError, ValueError):
        pipeline = StableDiffusionXLInpaintPipeline.from_pretrained(MODEL_ID, **kwargs)
    pipeline.enable_model_cpu_offload()
    pipeline.enable_vae_slicing()
    if hasattr(pipeline, "enable_vae_tiling"):
        pipeline.enable_vae_tiling()
    pipeline.set_progress_bar_config(disable=True)
    return pipeline


def generate_scene_frame_variants(
    *,
    prompt: str,
    aspect_ratio: str,
    seed: int,
    standard_output: str | Path,
    expanded_output: str | Path,
    source_image: str | Path | None = None,
) -> dict[str, Any]:
    """Generate a 16:9 source frame plus its separately outpainted IMAX composition."""
    if aspect_ratio not in {"1.43", "1.90", "2.39"}:
        raise ValueError("Scene expansion requires a 1.43:1 or 1.90:1 target.")
    import torch

    standard_path = Path(standard_output)
    expanded_path = Path(expanded_output)
    standard_path.parent.mkdir(parents=True, exist_ok=True)
    expanded_path.parent.mkdir(parents=True, exist_ok=True)

    pipeline = _load_pipeline()
    if source_image:
        with Image.open(source_image) as uploaded:
            standard, standard_mask, source_box = compose_standard_16x9_canvas(uploaded)
            source_copy = standard.crop(source_box)
        if standard_mask.getbbox():
            standard_result = pipeline(
                prompt=(
                    prompt
                    + " Complete this standard 16:9 frame by extending the same scene only "
                      "into the blank canvas bands. Preserve all existing image content, "
                      "camera perspective, lighting and color. Do not place bars or text."
                ),
                image=standard,
                mask_image=standard_mask,
                width=STANDARD_SIZE[0],
                height=STANDARD_SIZE[1],
                strength=0.88,
                num_inference_steps=int(os.environ.get("STUDIOVOICE_IMAX_BASE_STEPS", "18")),
                guidance_scale=6.5,
                generator=torch.Generator(device="cpu").manual_seed(int(seed)),
            )
            standard = standard_result.images[0].convert("RGB")
            del standard_result
            # Restore the uploaded pixels exactly; only the surrounding 16:9 bands
            # are model-generated.
            standard.paste(source_copy, (source_box[0], source_box[1]))
            torch.cuda.empty_cache()
    else:
        blank = standard_16x9_canvas()
        full_mask = Image.new("L", STANDARD_SIZE, 255)
        standard_generator = torch.Generator(device="cpu").manual_seed(int(seed))
        standard_result = pipeline(
            prompt=prompt + " Compose the standard widescreen 16:9 feature-film view.",
            image=blank,
            mask_image=full_mask,
            width=STANDARD_SIZE[0],
            height=STANDARD_SIZE[1],
            strength=0.99,
            num_inference_steps=int(os.environ.get("STUDIOVOICE_IMAX_BASE_STEPS", "18")),
            guidance_scale=6.5,
            generator=standard_generator,
        )
        standard = standard_result.images[0].convert("RGB")
        del standard_result
        torch.cuda.empty_cache()

    standard.save(standard_path, format="PNG", optimize=True)

    canvas, mask, source_box = compose_outpaint_canvas(standard, aspect_ratio)
    direction = (
        "above and below the existing frame" if aspect_ratio == "1.43"
        else "beyond the left and right edges of the existing frame"
    )
    expansion_prompt = (
        prompt
        + " Extend the exact same continuous location and instant "
        + direction
        + ". Continue the existing architecture, landscape, weather, lighting, atmosphere, "
          "camera perspective, color grade and environmental details. Preserve the scene's "
          "spatial geometry and do not duplicate subjects. Add only plausible scene content "
          "outside the existing image. Do not add text, subtitles, borders or black bars."
    )

    expansion_generator = torch.Generator(device="cpu").manual_seed(int(seed) + 1)
    expanded_result = pipeline(
        prompt=expansion_prompt,
        image=canvas,
        mask_image=mask,
        width=canvas.width,
        height=canvas.height,
        strength=0.92,
        num_inference_steps=int(os.environ.get("STUDIOVOICE_IMAX_EXPANSION_STEPS", "20")),
        guidance_scale=7.0,
        generator=expansion_generator,
    )
    expanded = expanded_result.images[0].convert("RGB")
    del expanded_result
    # Reinsert the standard 16:9 composition exactly. The generated image may
    # create only the surrounding area; the original source view stays intact.
    preserved_standard_region = canvas.crop(source_box)
    expanded.paste(preserved_standard_region, (source_box[0], source_box[1]))
    expanded.save(expanded_path, format="PNG", optimize=True)

    del pipeline
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    return {
        "standard_path": str(standard_path),
        "expanded_path": str(expanded_path),
        "standard_width": standard.width,
        "standard_height": standard.height,
        "expanded_width": expanded.width,
        "expanded_height": expanded.height,
        "aspect_ratio": aspect_ratio,
        "source_box": list(source_box),
        "model": MODEL_ID,
        "method": "sdxl_inpainting_outpaint",
    }
