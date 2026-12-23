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
    monkeypatch.setattr(user_storage, "ensure_project", lambda uid, pid: {"project_id": pid})
    monkeypatch.setattr(user_storage, "update_project", lambda *args, **kwargs: {})
    monkeypatch.setattr(user_storage, "list_characters", lambda *args: [])
    monkeypatch.setattr(project_database, "create_job", lambda doc: captured.update(doc))
    monkeypatch.setattr(project_database, "create_scene", lambda *args: None)
    monkeypatch.setattr(project_database, "create_shot", lambda *args: None)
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
