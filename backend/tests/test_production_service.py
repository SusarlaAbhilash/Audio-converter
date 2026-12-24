from backend.app import production_service, project_database, user_storage


def test_submit_production_persists_scenes_and_shots_before_queueing(monkeypatch):
    events = []
    jobs = {}
    scenes = {}
    shots = {}
    monkeypatch.setattr(project_database, "enabled", lambda: True)
    monkeypatch.setattr(user_storage, "ensure_project", lambda uid, pid: {"project_id": pid})
    monkeypatch.setattr(user_storage, "update_project", lambda uid, pid, values: {"project_id": pid, **values})
    monkeypatch.setattr(user_storage, "list_characters", lambda uid, pid: [
        {"name": "KARTHIK", "visual_style": "realistic", "asset_source": "upload", "canonical_image_uri": "gs://bucket/studiovoice/users/u/projects/p/reference.png"},
        {"name": "NILA", "visual_style": "realistic", "asset_source": "upload", "canonical_image_uri": "gs://bucket/studiovoice/users/u/projects/p/nila.png"},
    ])
    monkeypatch.setattr(project_database, "create_job", lambda doc: jobs.setdefault(doc["job_id"], dict(doc)))
    monkeypatch.setattr(project_database, "create_scene", lambda job_id, doc: scenes.setdefault((job_id, doc["scene_id"]), dict(doc)))
    monkeypatch.setattr(project_database, "create_shot", lambda job_id, scene_id, doc: shots.setdefault((job_id, scene_id, doc["shot_id"]), dict(doc)))
    monkeypatch.setattr(project_database, "update_job", lambda job_id, values: jobs[job_id].update(values) or jobs[job_id])
    monkeypatch.setattr(production_service, "_publish_event", lambda event: events.append(event))

    script = "INT. CONTROL ROOM - NIGHT\n\nKARTHIK\nThe signal is back.\n\nNILA\nDo not touch the receiver."
    job = production_service.submit_production(
        owner_uid="firebase-user", project_id="project-one", script=script,
        engine="conventional", visual_style="realistic", shot_duration=8,
        orientation="landscape",
    )

    assert job["status"] == "queued"
    assert job["subtitle_languages"] == ["en-IN", "te-IN"]
    assert job["scenes_total"] == 1
    assert job["shots_total"] >= 3
    assert events[0]["job_type"] == "production_shot"
    assert jobs[job["job_id"]]["status"] == "queued"
    assert len(scenes) == 1
    assert len(shots) == job["shots_total"]
    assert jobs[job["job_id"]]["character_refs"]["KARTHIK"].endswith("reference.png")


def test_ai_production_and_conventional_production_are_independent_modes(monkeypatch):
    captured = {}
    monkeypatch.setattr(project_database, "enabled", lambda: True)
    monkeypatch.setattr(user_storage, "ensure_project", lambda uid, pid: {
        "project_id": pid,
        "assignments": {"NARRATOR": {"gender": "male", "voices": {"en": "Anirban", "te": "Anirban"}}},
    })
    monkeypatch.setattr(user_storage, "update_project", lambda *args, **kwargs: {})
    monkeypatch.setattr(user_storage, "list_characters", lambda *args: [])
    monkeypatch.setattr(project_database, "create_job", lambda doc: captured.update(doc))
    monkeypatch.setattr(project_database, "create_scene", lambda *args: None)
    created_shots = []
    monkeypatch.setattr(project_database, "create_shot", lambda job_id, scene_id, shot: created_shots.append(dict(shot)))
    monkeypatch.setattr(project_database, "update_job", lambda job_id, values: captured.update(values) or captured)
    monkeypatch.setattr(production_service, "_publish_event", lambda event: None)
    job = production_service.submit_production(
        owner_uid="firebase-user", project_id="project-two",
        script="INT. ROOM - NIGHT\n\nA warning light flashes.",
        engine="ai", visual_style="3d", shot_duration=5, orientation="portrait",
    )
    assert job["engine"] == "ai"
    assert job["visual_style"] == "3d"
    assert captured["engine"] == "ai"
    assert captured["voice_assignments"]["NARRATOR"]["voices"]["en"] == "Anirban"
    narration_shot = next(shot for shot in created_shots if shot.get("narration_text"))
    assert narration_shot["speech_speaker"] == "NARRATOR"
    assert narration_shot["timeline_start_seconds"] > 0


def test_failed_shot_retries_only_that_shot_and_preserves_other_checkpoints(monkeypatch):
    job = {"job_id": "job-1", "attempt": 0, "status": "processing"}
    shot = {"shot_id": "shot-2", "scene_index": 1, "shot_index": 2, "attempt_count": 1, "status": "processing"}
    updates = []
    requeued = []
    monkeypatch.setattr(project_database, "get_job", lambda job_id: job)
    monkeypatch.setattr(project_database, "list_shots", lambda job_id, scene_id: [shot])
    monkeypatch.setattr(project_database, "update_shot", lambda job_id, scene_id, shot_id, values: updates.append(dict(values)))
    monkeypatch.setattr(project_database, "update_job", lambda job_id, values: job.update(values) or job)
    monkeypatch.setattr(production_service, "advance_production", lambda job_id: requeued.append(job_id))

    production_service.fail_production("job-1", "temporary worker failure", scene_id="scene-1", shot_id="shot-2")

    assert updates[0]["status"] == "queued"
    assert "retrying this shot" in updates[0]["stage_detail"]
    assert requeued == ["job-1"]
    assert job["status"] == "queued"


def test_shot_retry_limit_fails_job_without_deleting_completed_shots(monkeypatch):
    job = {"job_id": "job-2", "attempt": 0, "status": "processing"}
    shot = {"shot_id": "shot-3", "attempt_count": 3, "status": "processing"}
    updates = []
    requeued = []
    monkeypatch.setattr(project_database, "get_job", lambda job_id: job)
    monkeypatch.setattr(project_database, "list_shots", lambda job_id, scene_id: [shot])
    monkeypatch.setattr(project_database, "update_shot", lambda *args: updates.append(args))
    monkeypatch.setattr(project_database, "update_job", lambda job_id, values: job.update(values) or job)
    monkeypatch.setattr(production_service, "advance_production", lambda job_id: requeued.append(job_id))

    production_service.fail_production("job-2", "persistent render failure", scene_id="scene-1", shot_id="shot-3")

    assert job["status"] == "failed"
    assert "retry limit" in job["stage_detail"]
    assert requeued == []


def test_advance_production_uses_scene_pointer_without_scanning_all_shots(monkeypatch):
    job = {
        "job_id": "job-pointer",
        "job_type": "movie_production",
        "engine": "conventional",
        "status": "processing",
        "cancel_requested": False,
        "shots_total": 3,
        "shots_completed": 1,
        "scenes_total": 1,
        "progress": 30,
    }
    scene = {
        "scene_id": "scene-0001",
        "scene_index": 1,
        "shot_count": 3,
        "next_shot_index": 2,
    }
    pending = {
        "shot_id": "scene-0001-shot-0002",
        "scene_index": 1,
        "shot_index": 2,
        "shot_type": "dialogue_closeup",
        "status": "queued",
    }
    events = []
    monkeypatch.setattr(project_database, "get_job", lambda job_id: job)
    monkeypatch.setattr(project_database, "list_scenes", lambda job_id: [scene])
    monkeypatch.setattr(project_database, "get_shot", lambda *args: pending)
    monkeypatch.setattr(
        project_database,
        "list_shots",
        lambda *args: (_ for _ in ()).throw(AssertionError("advance must not scan shot documents")),
    )
    monkeypatch.setattr(project_database, "update_job", lambda job_id, values: job.update(values) or job)
    monkeypatch.setattr(production_service, "_publish_event", lambda event: events.append(event))

    result = production_service.advance_production("job-pointer")

    assert result == {
        "status": "processing",
        "scene_id": "scene-0001",
        "shot_id": "scene-0001-shot-0002",
    }
    assert events == [{
        "job_id": "job-pointer",
        "job_type": "production_shot",
        "engine": "conventional",
        "scene_id": "scene-0001",
        "shot_id": "scene-0001-shot-0002",
    }]


def test_complete_shot_commits_atomic_checkpoint_and_advances_once(monkeypatch):
    captured = {}
    monkeypatch.setattr(project_database, "get_job", lambda job_id: {
        "job_id": job_id, "status": "processing"
    })
    def fake_checkpoint(job_id, scene_id, shot_id, clip_uri, render_seconds, size_bytes, worker_id=None):
        captured.update({
            "worker_id": worker_id,
            "job_id": job_id, "scene_id": scene_id, "shot_id": shot_id,
            "clip_uri": clip_uri, "render_seconds": render_seconds, "size_bytes": size_bytes,
        })
        return {"newly_completed": True, "job": {"shots_completed": 1}}
    monkeypatch.setattr(project_database, "complete_shot_checkpoint", fake_checkpoint)
    monkeypatch.setattr(production_service, "advance_production", lambda job_id: {"status": "processing"})

    result = production_service.complete_shot(
        "job-complete", "scene-0001", "scene-0001-shot-0001",
        "gs://bucket/studiovoice-tmp/productions/job-complete/scene-0001/shot.mp4",
        37.5, 1048576,
    )

    assert result == {"status": "processing"}
    assert captured["shot_id"] == "scene-0001-shot-0001"
    assert captured["render_seconds"] == 37.5
    assert captured["size_bytes"] == 1048576


def test_duplicate_shot_completion_does_not_increment_again(monkeypatch):
    captured = {}
    monkeypatch.setattr(project_database, "get_job", lambda job_id: {
        "job_id": job_id, "status": "processing"
    })
    monkeypatch.setattr(project_database, "complete_shot_checkpoint", lambda *args, **kwargs: {
        "newly_completed": False, "job": {"shots_completed": 1}
    })
    monkeypatch.setattr(production_service, "advance_production", lambda job_id: captured.setdefault("advanced", job_id) or {"status": "processing"})

    production_service.complete_shot(
        "job-duplicate", "scene-0001", "scene-0001-shot-0001",
        "gs://bucket/clip.mp4", 37.5, 1048576,
    )

    assert captured["advanced"] == "job-duplicate"



def test_conventional_3d_job_resolves_only_project_owned_character_models(monkeypatch):
    jobs = {}
    events = []
    monkeypatch.setattr(project_database, "enabled", lambda: True)
    monkeypatch.setattr(user_storage, "ensure_project", lambda uid, pid: {"project_id": pid})
    monkeypatch.setattr(user_storage, "update_project", lambda *args, **kwargs: {})
    monkeypatch.setattr(user_storage, "list_characters", lambda uid, pid: [{
        "name": "RAVI",
        "description": "A young man with short dark hair and a navy jacket.",
        "visual_style": "3d",
        "asset_source": "upload",
        "canonical_image_uri": "gs://private-bucket/studiovoice/users/u/projects/p/ravi.png",
    }])
    monkeypatch.setattr(user_storage, "get_media", lambda uid, pid, aid: {
        "asset_id": aid,
        "user_id": uid,
        "project_id": pid,
        "media_type": "model",
        "filename": "ravi-rig.glb",
        "gs_uri": "gs://private-bucket/studiovoice/users/u/projects/p/ravi-rig.glb",
    })
    monkeypatch.setattr(project_database, "create_job", lambda doc: jobs.setdefault(doc["job_id"], dict(doc)))
    monkeypatch.setattr(project_database, "create_scene", lambda *args: None)
    monkeypatch.setattr(project_database, "create_shot", lambda *args: None)
    monkeypatch.setattr(project_database, "update_job", lambda job_id, values: jobs[job_id].update(values) or jobs[job_id])
    monkeypatch.setattr(production_service, "_publish_event", lambda event: events.append(event))

    job = production_service.submit_production(
        owner_uid="firebase-user",
        project_id="project-3d",
        script="INT. CONTROL ROOM - NIGHT\n\nRAVI\nThe signal is back.",
        engine="conventional",
        visual_style="3d",
        shot_duration=5,
        orientation="landscape",
        character_model_assets={"Ravi": "d" * 32},
    )

    persisted = jobs[job["job_id"]]
    assert persisted["character_profiles"][0]["name"] == "RAVI"
    assert persisted["character_model_refs"]["RAVI"].endswith("ravi-rig.glb")
    assert events[0]["job_type"] == "production_shot"


def test_conventional_3d_job_rejects_non_model_library_asset(monkeypatch):
    monkeypatch.setattr(project_database, "enabled", lambda: True)
    monkeypatch.setattr(user_storage, "ensure_project", lambda uid, pid: {"project_id": pid})
    monkeypatch.setattr(user_storage, "update_project", lambda *args, **kwargs: {})
    monkeypatch.setattr(user_storage, "list_characters", lambda uid, pid: [{
        "name": "RAVI", "description": "", "visual_style": "3d",
    }])
    monkeypatch.setattr(user_storage, "get_media", lambda *args: {"media_type": "image"})
    try:
        production_service.submit_production(
            owner_uid="firebase-user",
            project_id="project-3d",
            script="INT. CONTROL ROOM - NIGHT\n\nRAVI\nThe signal is back.",
            engine="conventional",
            visual_style="3d",
            character_model_assets={"RAVI": "e" * 32},
        )
    except production_service.ProductionError as exc:
        assert "3D model-library" in str(exc)
    else:
        raise AssertionError("Image asset was accepted as a rigged 3D model")


def test_ai_production_rejects_dialogue_without_language_voice_assignment(monkeypatch):
    monkeypatch.setattr(project_database, "enabled", lambda: True)
    monkeypatch.setattr(user_storage, "ensure_project", lambda uid, pid: {
        "project_id": pid, "assignments": {"KARTHIK": {"gender": "male", "voices": {"en": "", "te": ""}}}
    })
    monkeypatch.setattr(user_storage, "update_project", lambda *args, **kwargs: {})
    monkeypatch.setattr(user_storage, "list_characters", lambda *args: [])
    monkeypatch.setattr(project_database, "create_job", lambda doc: None)
    monkeypatch.setattr(production_service, "_publish_event", lambda event: None)

    try:
        production_service.submit_production(
            owner_uid="firebase-user",
            project_id="project-ai-voices",
            script="INT. ROOM - NIGHT\n\nKARTHIK\nThe signal is back.",
            engine="ai",
            visual_style="realistic",
            shot_duration=8,
        )
    except production_service.ProductionError as exc:
        assert "Assign a valid EN voice" in str(exc)
    else:
        raise AssertionError("AI Cinema accepted dialogue without a saved voice assignment")



def test_stale_assembly_recovery_releases_old_lease_before_requeue(monkeypatch):
    calls = []
    monkeypatch.setattr(production_service.project_database, "list_active_productions", lambda engine: [{
        "job_id": "stale-assembly",
        "engine": "conventional",
        "status": "processing",
        "current_stage": "assembling",
        "assembly_owner": "dead-worker",
        "heartbeat_at": "2000-01-01T00:00:00+00:00",
    }])
    monkeypatch.setattr(
        production_service.project_database,
        "release_assembly_lease",
        lambda job_id, worker_id: calls.append(("release", job_id, worker_id)),
    )
    monkeypatch.setattr(
        production_service,
        "advance_production",
        lambda job_id: calls.append(("advance", job_id)),
    )

    recovered = production_service.recover_stale_productions("conventional")

    assert recovered == 1
    assert calls == [
        ("release", "stale-assembly", "dead-worker"),
        ("advance", "stale-assembly"),
    ]


def test_cancel_queued_production_finalizes_without_waiting_for_a_worker(monkeypatch):
    job = {
        "job_id": "queued-cancel",
        "owner_uid": "owner",
        "job_type": "movie_production",
        "status": "queued",
        "current_stage": "queued",
        "started_at": None,
        "cancel_requested": False,
    }
    updates = []
    finalized = []
    monkeypatch.setattr(project_database, "get_job", lambda *args, **kwargs: job)
    def update_job(job_id, values, owner_uid=None):
        updates.append((dict(values), owner_uid))
        job.update(values)
        return job
    monkeypatch.setattr(project_database, "update_job", update_job)
    monkeypatch.setattr(
        project_database,
        "finalize_production_cancellation",
        lambda job_id, **kwargs: finalized.append((job_id, kwargs)) or {"status": "cancelled"},
    )

    result = production_service.request_cancel("queued-cancel", "owner")

    assert result["status"] == "cancelled"
    assert updates[0][0]["cancel_requested"] is True
    assert updates[0][1] == "owner"
    assert finalized[0][0] == "queued-cancel"


def test_cancel_processing_production_requests_safe_boundary_without_finalizing_early(monkeypatch):
    job = {
        "job_id": "active-cancel",
        "owner_uid": "owner",
        "job_type": "movie_production",
        "status": "processing",
        "current_stage": "rendering",
        "started_at": "2026-12-24T00:00:00+00:00",
        "cancel_requested": False,
    }
    finalized = []
    monkeypatch.setattr(project_database, "get_job", lambda *args, **kwargs: job)
    monkeypatch.setattr(
        project_database,
        "update_job",
        lambda job_id, values, owner_uid=None: job.update(values) or job,
    )
    monkeypatch.setattr(
        project_database,
        "finalize_production_cancellation",
        lambda *args, **kwargs: finalized.append(args) or {"status": "cancelled"},
    )

    result = production_service.request_cancel("active-cancel", "owner")

    assert result["cancel_requested"] is True
    assert result["status"] == "processing"
    assert finalized == []


def test_advance_production_finalizes_a_cancelled_job_without_publishing_another_shot(monkeypatch):
    job = {
        "job_id": "stop-at-boundary",
        "job_type": "movie_production",
        "engine": "conventional",
        "status": "processing",
        "cancel_requested": True,
    }
    finalized = []
    monkeypatch.setattr(project_database, "get_job", lambda job_id: job)
    monkeypatch.setattr(
        project_database,
        "finalize_production_cancellation",
        lambda job_id, **kwargs: finalized.append(job_id) or {"status": "cancelled"},
    )
    monkeypatch.setattr(
        project_database,
        "list_scenes",
        lambda *args: (_ for _ in ()).throw(AssertionError("Cancelled jobs must not queue another shot")),
    )

    result = production_service.advance_production("stop-at-boundary")

    assert result["status"] == "cancelled"
    assert finalized == ["stop-at-boundary"]


def test_complete_shot_finalizes_cancellation_without_advancing_to_another_shot(monkeypatch):
    calls = []
    monkeypatch.setattr(project_database, "get_job", lambda job_id: {"job_id": job_id, "status": "processing"})
    monkeypatch.setattr(
        project_database,
        "complete_shot_checkpoint",
        lambda *args, **kwargs: {"cancel_requested": True},
    )
    monkeypatch.setattr(
        project_database,
        "finalize_production_cancellation",
        lambda job_id, **kwargs: calls.append((job_id, kwargs)) or {"status": "cancelled"},
    )
    monkeypatch.setattr(
        production_service,
        "advance_production",
        lambda *args: (_ for _ in ()).throw(AssertionError("Cancelled job must not advance")),
    )

    result = production_service.complete_shot(
        "cancel-after-shot", "scene-0001", "scene-0001-shot-0001",
        "gs://bucket/temp/shot.mp4", 12.0, 4096, worker_id="worker-a",
    )

    assert result["status"] == "cancelled"
    assert calls[0][0] == "cancel-after-shot"
    assert calls[0][1]["worker_id"] == "worker-a"


def test_list_productions_finalizes_stuck_never_started_cancellation(monkeypatch):
    finalized = []
    stuck_job = {
        "job_id": "stuck-queued-job",
        "job_type": "movie_production",
        "owner_uid": "studiovoice-owner",
        "status": "queued",
        "current_stage": "queued",
        "started_at": None,
        "cancel_requested": True,
    }
    monkeypatch.setattr(project_database, "list_jobs", lambda uid, pid: [dict(stuck_job)])
    monkeypatch.setattr(
        project_database,
        "finalize_production_cancellation",
        lambda job_id, **kwargs: finalized.append((job_id, kwargs.get("owner_uid"))) or {
            **stuck_job,
            "status": "cancelled",
            "current_stage": "cancelled",
        },
    )

    items = production_service.list_productions("studiovoice-owner", "proj-1")

    assert len(items) == 1
    assert items[0]["status"] == "cancelled"
    assert finalized == [("stuck-queued-job", "studiovoice-owner")]


def test_request_cancel_finalizes_already_flagged_never_started_job(monkeypatch):
    finalized = []
    stuck_job = {
        "job_id": "already-flagged",
        "job_type": "movie_production",
        "owner_uid": "studiovoice-owner",
        "status": "queued",
        "current_stage": "queued",
        "started_at": None,
        "cancel_requested": True,
    }
    monkeypatch.setattr(project_database, "get_job", lambda job_id, owner_uid=None: dict(stuck_job))
    monkeypatch.setattr(
        project_database,
        "finalize_production_cancellation",
        lambda job_id, **kwargs: finalized.append(job_id) or {**stuck_job, "status": "cancelled"},
    )

    result = production_service.request_cancel("already-flagged", "studiovoice-owner")

    assert result["status"] == "cancelled"
    assert finalized == ["already-flagged"]
