"""Shared production clip storage, final MP4 assembly and cleanup."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from google.cloud import storage

from backend.app import project_database, user_storage
from backend.app.production_service import finish_production
from workers.conventional.spatial_audio import render_spatial_audio_mix
from backend.app.subtitles import DEFAULT_SUBTITLE_LANGUAGES, build_srt_content, subtitle_language


def save_intermediate_image(
    job_id: str, scene_id: str, shot_id: str, variant: str, local_path: str | Path
) -> dict[str, Any]:
    """Persist a recoverable 16:9 or outpainted scene-frame checkpoint."""
    if variant not in {"standard-16x9", "expanded-1.43", "expanded-1.90", "expanded-2.39"}:
        raise ValueError("Unknown production scene-frame variant.")
    path = Path(local_path)
    if not path.is_file():
        raise ValueError("Scene-frame generation did not produce a PNG.")
    object_name = (
        f"studiovoice-tmp/productions/{job_id}/{scene_id}/{shot_id}-{variant}.png"
    )
    blob = _bucket().blob(object_name)
    blob.upload_from_filename(str(path), content_type="image/png", timeout=900)
    return {
        "uri": f"gs://{blob.bucket.name}/{object_name}",
        "size_bytes": int(blob.size or path.stat().st_size),
        "variant": variant,
    }
from backend.app.cinema_export import normalize_export_profile, build_video_filter, video_encoder_args


def _project_id() -> str:
    return os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ["GCP_PROJECT_ID"]


def _bucket():
    name = os.environ["STUDIOVOICE_GCS_BUCKET"]
    return storage.Client(project=_project_id()).bucket(name)


def download_gcs_uri(uri: str, destination: str | Path) -> Path:
    if not uri.startswith("gs://"):
        raise ValueError("Media asset reference must be a gs:// URI.")
    bucket_name, object_name = uri[5:].split("/", 1)
    configured = os.environ["STUDIOVOICE_GCS_BUCKET"]
    if bucket_name != configured:
        raise ValueError("Media asset is outside the configured private bucket.")
    if not (
        object_name.startswith("studiovoice/users/")
        or object_name.startswith("studiovoice-tmp/productions/")
      ):
        raise ValueError("Media asset is outside the StudioVoice namespace.")
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = _bucket().blob(object_name)
    if not blob.exists():
        raise FileNotFoundError("Referenced production asset is missing from Cloud Storage.")
    blob.download_to_filename(str(path))
    return path


def save_intermediate_clip(job_id: str, scene_id: str, shot_id: str, local_path: str | Path) -> dict[str, Any]:
    path = Path(local_path)
    if not path.is_file():
        raise ValueError("Shot renderer did not produce an MP4.")
    object_name = f"studiovoice-tmp/productions/{job_id}/{scene_id}/{shot_id}.mp4"
    blob = _bucket().blob(object_name)
    blob.upload_from_filename(str(path), content_type="video/mp4", timeout=1800)
    return {"uri": f"gs://{blob.bucket.name}/{object_name}", "size_bytes": int(blob.size or path.stat().st_size)}


def save_intermediate_audio(job_id: str, scene_id: str, shot_id: str, local_path: str | Path) -> dict[str, Any]:
    path = Path(local_path)
    if not path.is_file():
        raise ValueError("AI dialogue synthesis did not produce a WAV file.")
    object_name = f"studiovoice-tmp/productions/{job_id}/{scene_id}/{shot_id}-dialogue.wav"
    blob = _bucket().blob(object_name)
    blob.upload_from_filename(str(path), content_type="audio/wav", timeout=600)
    return {"uri": f"gs://{blob.bucket.name}/{object_name}", "size_bytes": int(blob.size or path.stat().st_size)}


def _run(command: list[str], timeout: int = 7200) -> str:
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError("FFmpeg production assembly failed: " + (result.stderr or result.stdout)[-5000:])
    return result.stdout


def _write_srt(shots: list[dict[str, Any]], path: Path, target_language: str) -> None:
    path.write_text(build_srt_content(shots, target_language), encoding="utf-8")


def _concat_group(clips: list[Path], destination: Path) -> None:
    listing = destination.with_suffix(".txt")
    listing.write_text(
        "\n".join("file '" + p.as_posix().replace("'", "'\\''") + "'" for p in clips),
        encoding="utf-8",
    )
    try:
        _run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
            "-c", "copy", "-movflags", "+faststart", str(destination),
        ])
    except Exception:
        # Re-encode inconsistent source clips into one standard editing format.
        _run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-pix_fmt", "yuv420p", "-an", str(destination),
        ])
    finally:
        listing.unlink(missing_ok=True)


def _production_asset_index(job: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    """Index permanent source clips/audio already saved for an idempotent assembly retry."""
    assets: dict[tuple[str, str], dict[str, Any]] = {}
    for media_type in ("video", "audio", "image"):
        for item in user_storage.list_media(job["owner_uid"], job["project_id"], media_type):
            metadata = item.get("metadata") or {}
            if metadata.get("job_id") != job.get("job_id"):
                continue
            kind = str(metadata.get("kind") or "")
            shot_id = str(metadata.get("shot_id") or "")
            if shot_id and kind in {"production_shot_clip", "production_dialogue_audio"}:
                assets[(kind, shot_id)] = item
            elif shot_id and kind == "production_scene_frame":
                variant = str(metadata.get("variant") or "frame")
                assets[(kind + ":" + variant, shot_id)] = item
    return assets


def _save_permanent_shot_clip(
    job: dict[str, Any],
    shot: dict[str, Any],
    local_path: Path,
    assets: dict[tuple[str, str], dict[str, Any]],
) -> None:
    shot_id = str(shot["shot_id"])
    key = ("production_shot_clip", shot_id)
    if key in assets:
        return
    assets[key] = user_storage.save_generated_media(
        job["owner_uid"], job["project_id"], local_path,
        filename=f"{shot_id}.mp4",
        content_type="video/mp4",
        media_type="video",
        title=f"Scene {shot['scene_index']} · Shot {shot['shot_index']} · {job['engine']} cinema",
        metadata={
            "kind": "production_shot_clip",
            "job_id": job["job_id"],
            "engine": job["engine"],
            "scene_id": shot["scene_id"],
            "shot_id": shot_id,
            "scene_index": int(shot["scene_index"]),
            "shot_index": int(shot["shot_index"]),
        },
    )




def _save_permanent_scene_frame(
    job: dict[str, Any],
    shot: dict[str, Any],
    local_path: Path,
    variant: str,
    assets: dict[tuple[str, str], dict[str, Any]],
) -> None:
    if variant not in {"standard-16x9", "expanded-1.43", "expanded-1.90", "expanded-2.39"}:
        raise ValueError("Unknown saved production scene-frame variant.")
    shot_id = str(shot["shot_id"])
    key = ("production_scene_frame:" + variant, shot_id)
    if key in assets:
        return
    assets[key] = user_storage.save_generated_media(
        job["owner_uid"], job["project_id"], local_path,
        filename=shot_id + "-" + variant + ".png",
        content_type="image/png",
        media_type="image",
        title="Scene " + str(shot["scene_index"]) + " · Shot " + str(shot["shot_index"]) + " · " + variant,
        metadata={
            "kind": "production_scene_frame",
            "variant": variant,
            "job_id": job["job_id"],
            "engine": job["engine"],
            "scene_id": shot["scene_id"],
            "shot_id": shot_id,
            "scene_index": int(shot["scene_index"]),
            "shot_index": int(shot["shot_index"]),
        },
    )


def _save_permanent_dialogue_audio(
    job: dict[str, Any],
    shot: dict[str, Any],
    cue: dict[str, Any],
    local_path: Path,
    assets: dict[tuple[str, str], dict[str, Any]],
) -> None:
    shot_id = str(shot["shot_id"])
    key = ("production_dialogue_audio", shot_id)
    if key in assets:
        return
    speaker = str(cue.get("speaker") or shot.get("speech_speaker") or shot.get("speaker") or "NARRATOR")
    language = str(cue.get("language") or shot.get("speech_language") or "unknown")
    voice = str(cue.get("voice") or shot.get("speech_voice") or "")
    script_text = str(shot.get("dialogue_text") or shot.get("narration_text") or "")
    assets[key] = user_storage.save_generated_media(
        job["owner_uid"], job["project_id"], local_path,
        filename=f"{shot_id}-{language}.wav",
        content_type="audio/wav",
        media_type="audio",
        title=f"{speaker} · Scene {shot['scene_index']} · Shot {shot['shot_index']} dialogue",
        metadata={
            "kind": "production_dialogue_audio",
            "job_id": job["job_id"],
            "engine": job["engine"],
            "scene_id": shot["scene_id"],
            "shot_id": shot_id,
            "scene_index": int(shot["scene_index"]),
            "shot_index": int(shot["shot_index"]),
            "speaker": speaker,
            "language": language,
            "voice": voice,
            "timeline_start_seconds": float(cue.get("start_seconds", shot.get("timeline_start_seconds", 0))),
            "duration_seconds": float(cue.get("duration_seconds", 0)),
        },
        script_text=script_text,
    )


def _persist_recoverable_source_assets(
    job: dict[str, Any],
    shots: list[dict[str, Any]],
    assets: dict[tuple[str, str], dict[str, Any]],
    work: Path,
) -> None:
    """Backfill Library copies before any temporary checkpoint can be deleted."""
    for shot in shots:
        shot_id = str(shot["shot_id"])
        clip_key = ("production_shot_clip", shot_id)
        if clip_key not in assets:
            clip_path = work / f"recover-{shot_id}.mp4"
            download_gcs_uri(shot["output_uri"], clip_path)
            _save_permanent_shot_clip(job, shot, clip_path, assets)
            clip_path.unlink(missing_ok=True)
        frame_variants = (
            ("standard-16x9", shot.get("standard_frame_uri")),
            ("expanded-" + str(shot.get("expanded_frame_aspect") or ""), shot.get("expanded_frame_uri")),
        )
        for variant, frame_uri in frame_variants:
            if frame_uri and (("production_scene_frame:" + variant), shot_id) not in assets:
                frame_path = work / ( "recover-" + shot_id + "-" + variant + ".png")
                download_gcs_uri(frame_uri, frame_path)
                _save_permanent_scene_frame(job, shot, frame_path, variant, assets)
                frame_path.unlink(missing_ok=True)
        cue = shot.get("dialogue_audio_cue") or {}
        audio_key = ("production_dialogue_audio", shot_id)
        if cue.get("gs_uri") and audio_key not in assets:
            audio_path = work / f"recover-{shot_id}.wav"
            download_gcs_uri(cue["gs_uri"], audio_path)
            _save_permanent_dialogue_audio(job, shot, cue, audio_path, assets)
            audio_path.unlink(missing_ok=True)



def _create_standard_16x9_companion(
    source_path: Path,
    job: dict[str, Any],
    export_profile: dict[str, Any],
    destination: Path,
) -> dict[str, Any]:
    """Centre-crop an expanded 1.43/1.90 master to a separate 16:9 companion."""
    standard_profile = normalize_export_profile(
        resolution=export_profile["resolution"],
        frame_rate=int(export_profile["frame_rate"]),
        aspect_ratio="16:9",
        fit_mode="fill",
        video_codec=export_profile["video_codec"],
        audio_profile=export_profile["audio_profile"],
    )
    command = [
        "ffmpeg", "-y", "-i", str(source_path),
        "-map", "0:v:0", "-map", "0:a?", "-map", "0:s?",
        "-vf", build_video_filter(standard_profile, interpolate=False),
        *video_encoder_args(standard_profile),
        "-c:a", "copy", "-c:s", "copy",
        "-movflags", "+faststart", str(destination),
    ]
    _run(command, timeout=int(os.environ.get("STUDIOVOICE_ASSEMBLY_TIMEOUT", "21600")))
    probe = json.loads(_run([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate,avg_frame_rate,codec_name",
        "-of", "json", str(destination),
    ]))
    streams = probe.get("streams", [])
    if not streams:
        raise RuntimeError("The standard 16:9 companion has no video stream.")
    stream = streams[0]
    if (
        int(stream.get("width", 0)) != int(standard_profile["width"])
        or int(stream.get("height", 0)) != int(standard_profile["height"])
    ):
        raise RuntimeError("The standard companion does not match its requested 16:9 dimensions.")
    fps_text = str(stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "0/1")
    num, sep, den = fps_text.partition("/")
    actual_fps = float(num) / max(1.0, float(den if sep else 1))
    if abs(actual_fps - int(standard_profile["frame_rate"])) > 0.01:
        raise RuntimeError("The standard 16:9 companion has an incorrect frame rate.")
    if not destination.is_file() or destination.stat().st_size <= 0:
        raise RuntimeError("The standard 16:9 companion file is empty.")
    return standard_profile


def assemble_production(job_id: str) -> dict[str, Any]:
    job = project_database.get_job(job_id)
    if not job or job.get("job_type") != "movie_production":
        raise ValueError("Movie production job was not found.")
    if job.get("status") == "completed":
        return job

    # Idempotent recovery: the final binary may already be saved even if the
    # worker lost its acknowledgement before the Firestore job update completed.
    existing_output = next(
        (
            item for item in user_storage.list_media(job["owner_uid"], job["project_id"], "video")
            if (item.get("metadata") or {}).get("kind") == "full_movie_production"
            and (item.get("metadata") or {}).get("job_id") == job_id
        ),
        None,
    )
    if existing_output:
        recovery_shots = project_database.list_all_shots(job_id)
        asset_index = _production_asset_index(job)
        additional_outputs: list[dict[str, Any]] = []
        export_profile = job.get("export_profile") or normalize_export_profile()
        existing_standard = next(
            (item for item in user_storage.list_media(job["owner_uid"], job["project_id"], "video")
             if (item.get("metadata") or {}).get("kind") == "full_movie_production_standard_view"
             and (item.get("metadata") or {}).get("job_id") == job_id),
            None,
        )
        with tempfile.TemporaryDirectory(prefix=f"studiovoice-asset-recovery-{job_id[:8]}-") as recovery_dir:
            recovery_work = Path(recovery_dir)
            _persist_recoverable_source_assets(job, recovery_shots, asset_index, recovery_work)
            if export_profile.get("paired_standard_view") and not existing_standard:
                primary_path = recovery_work / "expanded-master.mp4"
                standard_path = recovery_work / "standard-16x9.mp4"
                download_gcs_uri(existing_output["gs_uri"], primary_path)
                standard_profile = _create_standard_16x9_companion(
                    primary_path, job, export_profile, standard_path
                )
                existing_standard = user_storage.save_generated_media(
                    job["owner_uid"], job["project_id"], standard_path,
                    filename="StudioVoice-" + job_id + "-standard-16x9.mp4",
                    content_type="video/mp4", media_type="video",
                    title="Standard widescreen 16:9 companion",
                    metadata={
                        "kind": "full_movie_production_standard_view", "job_id": job_id,
                        "paired_master_asset_id": existing_output["asset_id"],
                        "width": standard_profile["width"], "height": standard_profile["height"],
                        "fps": standard_profile["frame_rate"], "aspect_ratio": "16:9",
                        "source_aspect_ratio": export_profile["aspect_ratio"],
                    },
                )
        if existing_standard:
            additional_outputs.append(existing_standard)
        completed = finish_production(job_id, existing_output, additional_media_records=additional_outputs)
        for blob in _bucket().list_blobs(prefix=f"studiovoice-tmp/productions/{job_id}/"):
            try:
                blob.delete()
            except Exception:
                pass
        return completed

    shots = project_database.list_all_shots(job_id)
    if not shots or any(shot.get("status") != "completed" for shot in shots):
        raise ValueError("Not all screenplay shots have completed; final assembly is not ready.")

    scenes = project_database.list_scenes(job_id)
    shot_duration = int(job.get("shot_duration_seconds", 8))
    max_output = int(os.environ.get("STUDIOVOICE_MAX_OUTPUT_BYTES", str(8 * 1024**3)))
    batch_size = int(os.environ.get("STUDIOVOICE_ASSEMBLY_BATCH_SHOTS", "8"))
    bucket = _bucket()
    temporary_prefix = f"studiovoice-tmp/productions/{job_id}/"
    asset_index = _production_asset_index(job)

    with tempfile.TemporaryDirectory(prefix=f"studiovoice-assembly-{job_id[:8]}-") as temp:
        work = Path(temp)
        batch_files: list[Path] = []
        ordered = sorted(shots, key=lambda item: (int(item["scene_index"]), int(item["shot_index"])))

        for group_index in range(0, len(ordered), batch_size):
            group = ordered[group_index:group_index + batch_size]
            local_clips: list[Path] = []
            for clip_index, shot in enumerate(group):
                local = work / f"clip-{group_index + clip_index:06d}.mp4"
                download_gcs_uri(shot["output_uri"], local)
                _save_permanent_shot_clip(job, shot, local, asset_index)
                for variant, frame_uri in (
                    ("standard-16x9", shot.get("standard_frame_uri")),
                    ("expanded-" + str(shot.get("expanded_frame_aspect") or ""), shot.get("expanded_frame_uri")),
                ):
                    if frame_uri:
                        key = ("production_scene_frame:" + variant, str(shot["shot_id"]))
                        if key not in asset_index:
                            frame_path = work / (str(shot["shot_id"]) + "-" + variant + ".png")
                            download_gcs_uri(frame_uri, frame_path)
                            _save_permanent_scene_frame(job, shot, frame_path, variant, asset_index)
                            frame_path.unlink(missing_ok=True)
                local_clips.append(local)
            batch = work / f"batch-{len(batch_files):05d}.mp4"
            _concat_group(local_clips, batch)
            batch_files.append(batch)
            for local in local_clips:
                local.unlink(missing_ok=True)

        silent_movie = work / "movie-silent.mp4"
        _concat_group(batch_files, silent_movie)
        # Reclaim the intermediate batch files before writing the final muxed MP4.
        # Peak local use is therefore approximately two copies of the encoded movie,
        # rather than three, on the conventional worker's 24 GB disk.
        for batch_path in batch_files:
            batch_path.unlink(missing_ok=True)
        subtitle_tracks: list[dict[str, str]] = []
        raw_subtitle_languages = job.get("subtitle_languages")
        requested_subtitle_languages = (
            list(raw_subtitle_languages) if raw_subtitle_languages is not None else []
        )
        subtitle_api_key = (
            project_database.get_subtitle_translation_api_key(str(job["owner_uid"]))
            if project_database.enabled() else None
        )
        for language_code in requested_subtitle_languages:
            language = subtitle_language(str(language_code))
            subtitle_path = work / f"subtitles-{language_code}.srt"
            subtitle_path.write_text(
                build_srt_content(ordered, str(language_code), api_key=subtitle_api_key),
                encoding="utf-8",
            )
            if subtitle_path.stat().st_size:
                subtitle_tracks.append({"path": str(subtitle_path), **language})

        total_movie_seconds = sum(float(shot.get("duration_seconds", shot_duration)) for shot in ordered)
        spatial_cues: list[dict[str, Any]] = []
        if job.get("audio_uri"):
            main_audio_path = work / "production-main-audio"
            download_gcs_uri(job["audio_uri"], main_audio_path)
            spatial_cues.append({
                "source_path": str(main_audio_path),
                "start_seconds": 0,
                "duration_seconds": total_movie_seconds,
                "from_azimuth": float(job.get("main_audio_azimuth", 0)),
                "to_azimuth": float(job.get("main_audio_azimuth", 0)),
                # Preserve stereo beds at centre, but collapse an off-centre
                # mono/stereo dialogue master to a point source so rear/side
                # positioning is honoured even when the uploaded WAV is stereo.
                "mode": "point" if abs(float(job.get("main_audio_azimuth", 0))) > 0.001 else "auto",
            })
        for cue_index, cue in enumerate(job.get("audio_cues") or []):
            source_uri = cue.get("gs_uri")
            if not source_uri:
                raise RuntimeError(f"Audio cue {cue_index + 1} has no verified Cloud Storage reference.")
            cue_path = work / f"spatial-cue-{cue_index:03d}"
            download_gcs_uri(source_uri, cue_path)
            spatial_cues.append({
                **cue,
                "source_path": str(cue_path),
            })

        # AI Cinema speech WAVs are durable per-shot checkpoints. They are mixed
        # onto the movie timeline during final assembly and survive shot retries.
        dialogue_cues = [
            (shot_index, shot.get("dialogue_audio_cue"))
            for shot_index, shot in enumerate(ordered)
            if (shot.get("dialogue_audio_cue") or {}).get("gs_uri")
        ]
        for cue_index, (shot_index, cue) in enumerate(dialogue_cues):
            cue_path = work / f"dialogue-cue-{cue_index:05d}.wav"
            download_gcs_uri(cue["gs_uri"], cue_path)
            shot = ordered[shot_index]
            _save_permanent_dialogue_audio(job, shot, cue, cue_path, asset_index)
            spatial_cues.append({
                **cue,
                "source_path": str(cue_path),
                "from_azimuth": float(cue.get("from_azimuth", 0)),
                "to_azimuth": float(cue.get("to_azimuth", 0)),
                "mode": cue.get("mode", "point"),
            })

        surround_master = work / "movie-audio-5.1.wav"
        stereo_master = work / "movie-audio-stereo.wav"
        mix_summary = render_spatial_audio_mix(
            spatial_cues,
            total_movie_seconds,
            surround_master,
            stereo_master,
            work / "spatial-audio-work",
            chunk_seconds=int(os.environ.get("STUDIOVOICE_AUDIO_MIX_CHUNK_SECONDS", "5")),
        )

        legacy_aspect = "9:16" if job.get("orientation") == "portrait" else "16:9"
        export_profile = job.get("export_profile") or normalize_export_profile(
            resolution="720p", frame_rate=24, aspect_ratio=legacy_aspect,
            fit_mode="fit", video_codec="h264", audio_profile="dual_ac3",
        )
        audio_profile = export_profile["audio_profile"]
        video_filter = build_video_filter(export_profile)
        encoder_args = video_encoder_args(export_profile)

        # WAV master is a separate durable Library asset; MP4 stays easy to preview.
        wav_master_asset = None
        if audio_profile == "wav_master":
            wav_master_asset = next(
                (item for item in user_storage.list_media(job["owner_uid"], job["project_id"], "audio")
                 if (item.get("metadata") or {}).get("kind") == "full_movie_audio_master"
                 and (item.get("metadata") or {}).get("job_id") == job_id),
                None,
            )
            if not wav_master_asset:
                wav_master_path = work / "movie-audio-master-5.1.wav"
                _run([
                    "ffmpeg", "-y", "-i", str(surround_master),
                    "-c:a", "pcm_s24le", "-ar", "48000", "-ac", "6", str(wav_master_path),
                ])
                wav_master_asset = user_storage.save_generated_media(
                    job["owner_uid"], job["project_id"], wav_master_path,
                    filename="StudioVoice-" + job_id + "-audio-5.1-master.wav",
                    content_type="audio/wav", media_type="audio",
                    title="Movie audio master · 5.1 · 24-bit PCM",
                    metadata={
                        "kind": "full_movie_audio_master", "job_id": job_id,
                        "engine": job["engine"], "codec": "pcm_s24le",
                        "channels": 6, "channel_layout": "5.1",
                        "sample_rate": 48000, "bit_depth": 24,
                    },
                )

        final_path = work / ("studiovoice-" + job_id + ".mp4")
        command = [
            "ffmpeg", "-y",
            "-i", str(silent_movie),
            "-i", str(surround_master),
            "-i", str(stereo_master),
        ]
        for track in subtitle_tracks:
            command.extend(["-i", track["path"]])
        command.extend([
            "-map", "0:v:0", "-vf", video_filter,
            "-r", str(export_profile["frame_rate"]), "-fps_mode", "cfr",
            *encoder_args,
        ])
        if audio_profile == "dual_ac3":
            command.extend([
                "-map", "1:a:0", "-map", "2:a:0",
                "-c:a:0", "ac3", "-b:a:0", "640k", "-ar:a:0", "48000", "-ac:a:0", "6",
                "-tag:a:0", "ac-3", "-metadata:s:a:0", "title=AC-3 5.1 Surround · 640 kbps",
                "-disposition:a:0", "default",
                "-c:a:1", "ac3", "-b:a:1", "224k", "-ar:a:1", "48000", "-ac:a:1", "2",
                "-tag:a:1", "ac-3", "-metadata:s:a:1", "title=AC-3 Stereo 2.0 · 224 kbps",
                "-disposition:a:1", "0",
            ])
        elif audio_profile == "surround_ac3":
            command.extend([
                "-map", "1:a:0",
                "-c:a:0", "ac3", "-b:a:0", "640k", "-ar:a:0", "48000", "-ac:a:0", "6",
                "-tag:a:0", "ac-3", "-metadata:s:a:0", "title=AC-3 5.1 Surround · 640 kbps",
                "-disposition:a:0", "default",
            ])
        else:
            command.extend([
                "-map", "2:a:0",
                "-c:a:0", "aac", "-b:a:0", "320k", "-ar:a:0", "48000", "-ac:a:0", "2",
                "-metadata:s:a:0", "title=AAC Stereo 2.0 · 320 kbps",
                "-disposition:a:0", "default",
            ])
        for subtitle_index, track in enumerate(subtitle_tracks):
            command.extend(["-map", str(3 + subtitle_index) + ":s:0"])
        if subtitle_tracks:
            command.extend(["-c:s", "mov_text"])
            for subtitle_index, track in enumerate(subtitle_tracks):
                command.extend([
                    "-metadata:s:s:" + str(subtitle_index), "language=" + track["track_language"],
                    "-metadata:s:s:" + str(subtitle_index), "title=" + track["label"],
                    "-disposition:s:" + str(subtitle_index), "default" if subtitle_index == 0 else "0",
                ])
        command.extend([
            "-t", "{:.3f}".format(total_movie_seconds),
            "-movflags", "+faststart", str(final_path),
        ])
        _run(command, timeout=int(os.environ.get("STUDIOVOICE_ASSEMBLY_TIMEOUT", "21600")))

        # Verify actual encoded frames and streams, not just job metadata.
        video_probe = json.loads(_run([
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=codec_name,width,height,pix_fmt,r_frame_rate,avg_frame_rate",
            "-of", "json", str(final_path),
        ]))
        video_streams = video_probe.get("streams", [])
        if not video_streams:
            raise RuntimeError("Final MP4 contains no video stream.")
        video_stream = video_streams[0]
        expected_codec = "hevc" if export_profile["video_codec"] == "hevc" else "h264"
        if (video_stream.get("codec_name") != expected_codec
                or int(video_stream.get("width", 0)) != int(export_profile["width"])
                or int(video_stream.get("height", 0)) != int(export_profile["height"])
                or video_stream.get("pix_fmt") not in {"yuv420p", "yuvj420p"}):
            raise RuntimeError("Final MP4 video does not match the requested output profile: " + str(video_stream))
        rate_text = str(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate") or "0/1")
        numerator, separator, denominator = rate_text.partition("/")
        actual_fps = float(numerator) / max(1.0, float(denominator if separator else 1))
        if abs(actual_fps - int(export_profile["frame_rate"])) > 0.01:
            raise RuntimeError("Final MP4 has an unexpected frame rate: {:.3f} FPS".format(actual_fps))

        audio_probe = json.loads(_run([
            "ffprobe", "-v", "error", "-select_streams", "a",
            "-show_entries", "stream=codec_name,channels,sample_rate,bit_rate,channel_layout",
            "-of", "json", str(final_path),
        ]))
        audio_streams = audio_probe.get("streams", [])
        expected_tracks = export_profile["audio_tracks"]
        if len(audio_streams) != len(expected_tracks):
            raise RuntimeError("Final MP4 contains {} audio tracks; expected {}.".format(
                len(audio_streams), len(expected_tracks)))
        for index, pair in enumerate(zip(audio_streams, expected_tracks)):
            stream, expected = pair
            if stream.get("codec_name") != expected["codec"] or int(stream.get("channels", 0)) != expected["channels"]:
                raise RuntimeError("Final MP4 audio track {} has an unexpected codec/channel count.".format(index + 1))
            if int(stream.get("sample_rate", 0)) != 48000:
                raise RuntimeError("Final MP4 audio track {} is not 48 kHz.".format(index + 1))
            if stream.get("channel_layout") != expected["channel_layout"]:
                raise RuntimeError("Final MP4 audio track {} has an unexpected channel layout.".format(index + 1))
            actual_bitrate = int(stream.get("bit_rate", 0) or 0)
            expected_bitrate = int(expected.get("bitrate_bps", 0))
            if actual_bitrate and expected_bitrate:
                if stream.get("codec_name") == "aac":
                    if actual_bitrate < 64000 or actual_bitrate > int(expected_bitrate * 1.5):
                        raise RuntimeError("Final MP4 audio track {} has an unexpected bitrate.".format(index + 1))
                elif abs(actual_bitrate - expected_bitrate) > 2000:
                    raise RuntimeError("Final MP4 audio track {} has an unexpected bitrate.".format(index + 1))

        subtitle_probe = json.loads(_run([
            "ffprobe", "-v", "error", "-select_streams", "s",
            "-show_entries", "stream=codec_name:stream_tags=language,title",
            "-of", "json", str(final_path),
        ]))
        subtitle_streams = subtitle_probe.get("streams", [])
        if len(subtitle_streams) != len(subtitle_tracks):
            raise RuntimeError("Final MP4 contains an unexpected subtitle track count.")
        if any(stream.get("codec_name") != "mov_text" for stream in subtitle_streams):
            raise RuntimeError("Final MP4 contains an unexpected subtitle codec.")

        file_size = final_path.stat().st_size
        if file_size <= 0 or file_size > max_output:
            raise RuntimeError(
                f"Final MP4 is {file_size / 1024**3:.2f} GiB; configured output maximum is {max_output / 1024**3:.2f} GiB."
            )
        media = user_storage.save_generated_media(
            job["owner_uid"],
            job["project_id"],
            final_path,
            filename=f"StudioVoice-{job_id}.mp4",
            content_type="video/mp4",
            media_type="video",
            title=f"Movie production · {job['engine']} cinema",
            metadata={
                "kind": "full_movie_production",
                "job_id": job_id,
                "engine": job["engine"],
                "visual_style": job["visual_style"],
                "scene_count": job["scenes_total"],
                "shot_count": job["shots_total"],
                "shot_duration_seconds": shot_duration,
                "fps": int(export_profile["frame_rate"]),
                "resolution": export_profile["resolution"],
                "width": int(export_profile["width"]),
                "height": int(export_profile["height"]),
                "aspect_ratio": export_profile["aspect_ratio"],
                "actual_aspect_ratio": export_profile["actual_aspect_ratio"],
                "raster_standard": export_profile["raster_standard"],
                "fit_mode": export_profile["fit_mode"],
                "video_codec": export_profile["video_codec"],
                "pixel_format": export_profile["pixel_format"],
                "frame_interpolation": export_profile["frame_interpolation"],
                "audio_profile": audio_profile,
                "audio_tracks": export_profile["audio_tracks"],
                "separate_audio_master_asset_id": (wav_master_asset or {}).get("asset_id"),
                "spatial_audio_cues": int(mix_summary["audio_cues"]),
                "generated_dialogue_cues": len(dialogue_cues),
                "saved_shot_clips": sum(1 for kind, _ in asset_index if kind == "production_shot_clip"),
                "saved_dialogue_audio_files": sum(1 for kind, _ in asset_index if kind == "production_dialogue_audio"),
                "spatial_audio_layout": "5.1 + stereo" if audio_profile == "dual_ac3" else ("5.1" if audio_profile == "surround_ac3" else "stereo delivery"),
                "subtitle_tracks": [
                    {"language": track["code"], "label": track["label"], "codec": "mov_text"}
                    for track in subtitle_tracks
                ],
            },
        )
        additional_outputs: list[dict[str, Any]] = []
        if export_profile.get("paired_standard_view"):
            standard_path = work / "movie-standard-16x9.mp4"
            standard_profile = _create_standard_16x9_companion(
                final_path, job, export_profile, standard_path
            )
            standard_size = standard_path.stat().st_size
            if standard_size <= 0 or standard_size > max_output:
                raise RuntimeError("The standard 16:9 companion exceeds the configured output size limit.")
            standard_media = user_storage.save_generated_media(
                job["owner_uid"], job["project_id"], standard_path,
                filename="StudioVoice-" + job_id + "-standard-16x9.mp4",
                content_type="video/mp4", media_type="video",
                title="Standard widescreen 16:9 companion",
                metadata={
                    "kind": "full_movie_production_standard_view",
                    "job_id": job_id,
                    "paired_master_asset_id": media["asset_id"],
                    "width": standard_profile["width"],
                    "height": standard_profile["height"],
                    "fps": standard_profile["frame_rate"],
                    "aspect_ratio": "16:9",
                    "source_aspect_ratio": export_profile["aspect_ratio"],
                },
            )
            additional_outputs.append(standard_media)

    # Commit the final output IDs in Firestore before deleting any shot checkpoints.
    # If this update fails, all intermediate shots remain available for a retry.
    completed = finish_production(job_id, media, additional_media_records=additional_outputs)

    # Temporary shot and dialogue checkpoints are removed only after the final
    # movie AND their permanent per-shot Library copies are durable. Library assets
    # are user-owned and are never removed by this worker cleanup.
    for blob in bucket.list_blobs(prefix=temporary_prefix):
        try:
            blob.delete()
        except Exception:
            pass

    return completed
