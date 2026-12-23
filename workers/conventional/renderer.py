"""Conventional, non-generative 2D/2.5D cinematic shot renderer.

Uses Pillow + FFmpeg only. It animates uploaded artwork/character references using
deterministic pan/zoom, layered composition, grading and subtitles. It does not
invent photographic characters or environments; those must be supplied as assets.
"""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont


def _font(size: int, bold: bool = False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold
        else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def _palette(seed_text: str) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    value = int(hashlib.sha256(seed_text.encode("utf-8")).hexdigest()[:8], 16)
    hue = value % 360
    if hue < 60:
        return (18, 28, 42), (150, 86, 52)
    if hue < 120:
        return (12, 34, 34), (106, 112, 68)
    if hue < 180:
        return (12, 24, 44), (66, 105, 122)
    if hue < 240:
        return (22, 19, 40), (102, 72, 120)
    if hue < 300:
        return (38, 22, 24), (142, 86, 72)
    return (20, 26, 38), (132, 106, 68)


def _gradient(size: tuple[int, int], top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    width, height = size
    image = Image.new("RGB", size)
    draw = ImageDraw.Draw(image)
    for y in range(height):
        t = y / max(1, height - 1)
        color = tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
        draw.line((0, y, width, y), fill=color)
    return image


def make_cinematic_plate(
    scene: dict[str, Any],
    shot: dict[str, Any],
    visual_style: str,
    orientation: str,
    reference_image: str | None,
    destination: str | Path,
    background_image: str | None = None,
) -> Path:
    width, height = (720, 1280) if orientation == "portrait" else (1280, 720)
    title = str(scene.get("heading", "UNTITLED SCENE"))
    shot_text = str(shot.get("visual_direction") or shot.get("prompt") or "")
    top, bottom = _palette(title + shot_text)
    base = _gradient((width, height), top, bottom).convert("RGBA")
    draw = ImageDraw.Draw(base, "RGBA")

    # Procedural, deterministic production-art motifs (not generated imagery).
    draw.ellipse((width * .45, height * .08, width * 1.2, height * .83),
                 fill=(*bottom, 40))
    draw.rectangle((0, height * .68, width, height),
                   fill=(5, 8, 14, 145))
    for i in range(8):
        y = int(height * (.25 + i * .045))
        draw.line((0, y, width, y + int(height * .08)), fill=(255, 255, 255, 10), width=2)
    # A configurable location plate makes the storyboard legible in review mode.
    draw.rounded_rectangle((width * .055, height * .055, width * .73, height * .13),
                           radius=12, fill=(4, 6, 11, 135), outline=(225, 195, 151, 100), width=2)
    draw.text((width * .075, height * .07), title[:86], font=_font(max(14, int(width * .018)), True),
              fill=(247, 234, 212, 245))

    background = Image.open(background_image).convert("RGB") if background_image else None
    character = Image.open(reference_image).convert("RGB") if reference_image else None
    if background:
        # User-supplied environment artwork fills the shot; no generative image model is called.
        bg = ImageOpsFit(background, (width, height), cover=True)
        bg = ImageEnhance.Brightness(bg).enhance(.62)
        base.alpha_composite(bg.convert("RGBA"))
    elif character:
        bg = ImageOpsFit(character, (width, height), cover=True).filter(ImageFilter.GaussianBlur(28))
        bg = ImageEnhance.Brightness(bg).enhance(.48)
        base.alpha_composite(bg.convert("RGBA"))
    if character:
        # The character remains a 2D reference plate; this is an animatic, not facial/body rigging.
        portrait_h = int(height * (.67 if shot.get("shot_type") == "establishing" else .74))
        portrait_w = int(width * (.42 if shot.get("shot_type") == "establishing" else .54))
        portrait = ImageOpsFit(character, (portrait_w, portrait_h), cover=True)
        portrait = ImageEnhance.Contrast(portrait).enhance(1.08)
        px = int(width * (.54 if shot.get("shot_type") == "establishing" else .23))
        px = min(max(18, px), width - portrait_w - 18)
        py = int(height * .15)
        frame = Image.new("RGBA", (portrait_w + 12, portrait_h + 12), (5, 6, 10, 205))
        frame.alpha_composite(portrait.convert("RGBA"), (6, 6))
        base.alpha_composite(frame, (px - 6, py - 6))
    if background or character:
        draw = ImageDraw.Draw(base, "RGBA")
        draw.rectangle((0, height * .80, width, height), fill=(0, 0, 0, 190))

    # Keep the scene heading above any optional photographic reference plate.
    draw = ImageDraw.Draw(base, "RGBA")
    draw.rounded_rectangle((width * .055, height * .055, width * .73, height * .13),
                           radius=12, fill=(4, 6, 11, 145), outline=(225, 195, 151, 100), width=2)
    draw.text((width * .075, height * .07), title[:86], font=_font(max(14, int(width * .018)), True),
              fill=(247, 234, 212, 245))

    speaker = str(shot.get("speaker") or "")
    dialogue = str(shot.get("dialogue_text") or "")
    if speaker:
        draw.text((width * .065, height * .835), speaker[:50].upper(),
                  font=_font(max(15, int(width * .022)), True), fill=(232, 190, 132, 255))
    if dialogue:
        wrapped = wrap_for_width(dialogue, max_chars=68 if orientation == "landscape" else 34)
        y = int(height * .88)
        for line in wrapped[:3]:
            draw.text((width * .065, y), line, font=_font(max(15, int(width * .021))),
                      fill=(255, 255, 255, 248), stroke_width=1, stroke_fill=(0, 0, 0, 180))
            y += int(height * .037)

    # A subtle grade and vignette keeps the still from looking like a raw upload.
    rgb = base.convert("RGB")
    if visual_style == "2d":
        rgb = ImageEnhance.Color(rgb).enhance(1.18)
        edges = rgb.convert("L").filter(ImageFilter.FIND_EDGES).point(lambda value: min(70, int(value * .45)))
        outline = Image.new("RGB", rgb.size, (24, 27, 33))
        rgb = Image.composite(outline, rgb, edges)
    elif visual_style == "3d":
        rgb = ImageEnhance.Color(rgb).enhance(.95)
        # A restrained centre highlight and darker edges create a rendered-card look.
        vignette = Image.new("L", rgb.size, 0)
        vdraw = ImageDraw.Draw(vignette)
        vdraw.ellipse((-width * .18, -height * .25, width * 1.18, height * 1.12), fill=210)
        vignette = vignette.filter(ImageFilter.GaussianBlur(max(18, width // 28)))
        rgb = Image.composite(rgb, Image.new("RGB", rgb.size, (7, 9, 13)), vignette)
    else:
        rgb = ImageEnhance.Color(rgb).enhance(.82)
    rgb = ImageEnhance.Contrast(rgb).enhance(1.06)
    output = Path(destination)
    output.parent.mkdir(parents=True, exist_ok=True)
    rgb.save(output, format="JPEG", quality=92, optimize=True)
    return output


def ImageOpsFit(image: Image.Image, size: tuple[int, int], cover: bool = False) -> Image.Image:
    width, height = size
    source = image.copy()
    ratio = max(width / source.width, height / source.height) if cover else min(width / source.width, height / source.height)
    resized = source.resize((int(source.width * ratio), int(source.height * ratio)), Image.Resampling.LANCZOS)
    left = max(0, (resized.width - width) // 2)
    top = max(0, (resized.height - height) // 2)
    return resized.crop((left, top, left + width, top + height))


def wrap_for_width(text: str, max_chars: int = 68) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = (current + " " + word).strip()
        if len(candidate) > max_chars and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def render_conventional_shot(
    *,
    scene: dict[str, Any],
    shot: dict[str, Any],
    visual_style: str,
    orientation: str,
    duration_seconds: int,
    destination: str | Path,
    reference_image: str | None = None,
    background_image: str | None = None,
    character_profiles: dict[str, dict[str, Any]] | None = None,
    actor_names: list[str] | None = None,
) -> Path:
    # The 3D visual style is a genuine Blender scene render, not an image-card
    # treatment. Keep the existing deterministic 2D/2.5D modes unchanged.
    if visual_style == "3d":
        from workers.conventional.three_d_renderer import render_blender_3d_shot

        return render_blender_3d_shot(
            scene=scene,
            shot=shot,
            orientation=orientation,
            duration_seconds=duration_seconds,
            destination=destination,
            character_profiles=character_profiles,
            actor_names=actor_names,
            background_image=background_image,
        )

    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    still = destination.with_suffix(".jpg")
    make_cinematic_plate(
        scene, shot, visual_style, orientation, reference_image, still,
        background_image=background_image,
    )
    width, height = (720, 1280) if orientation == "portrait" else (1280, 720)
    frames = duration_seconds * 24
    # Deterministic slow camera push with a slight horizontal drift.
    zoom = "min(zoom+0.00045,1.10)"
    x = "iw/2-(iw/zoom/2)+sin(on/45)*iw*0.008"
    y = "ih/2-(ih/zoom/2)"
    vf = (
        f"scale={width*2}:{height*2}:force_original_aspect_ratio=increase,"
        f"crop={width*2}:{height*2},"
        f"zoompan=z='{zoom}':x='{x}':y='{y}':d={frames}:s={width}x{height}:fps=24,"
        "eq=contrast=1.04:saturation=0.88:brightness=-0.015,format=yuv420p"
    )
    command = [
        "ffmpeg", "-y", "-loop", "1", "-i", str(still),
        "-t", str(duration_seconds), "-vf", vf,
        "-r", "24", "-an", "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "22", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(destination),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=1200)
    try:
        still.unlink(missing_ok=True)
    except OSError:
        pass
    if result.returncode != 0 or not destination.is_file() or destination.stat().st_size < 1024:
        raise RuntimeError("Conventional shot render failed: " + (result.stderr or result.stdout)[-3000:])
    return destination
