from backend.app import audio_jobs, project_database, user_storage


def test_submit_audio_render_creates_a_durable_job_and_publishes(monkeypatch):
    captured = {}
    published = []
    monkeypatch.setattr(project_database, "enabled", lambda: True)
    monkeypatch.setattr(user_storage, "ensure_project", lambda uid, pid: {"project_id": pid})
    monkeypatch.setattr(user_storage, "update_project", lambda *args, **kwargs: {})
    def fake_create_audio_job(job, script):
        captured.update(job)
        captured["script_snapshot"] = script
    monkeypatch.setattr(project_database, "create_audio_render_job", fake_create_audio_job)
    monkeypatch.setattr(audio_jobs, "_publish", published.append)
    monkeypatch.setattr(audio_jobs, "get_voice", lambda voice_id: {
        "id": voice_id, "gender": "male", "trained_languages": ["en", "te"],
    })

    job = audio_jobs.submit_audio_render(
        owner_uid="firebase-user",
        project_id="movie-one",
        script="INT. ROOM - NIGHT\n\nKARTHIK\nThe signal is back.",
        assignments={"KARTHIK": {"gender": "male", "voices": {"en": "Anirban"}}},
        language="en",
        pause_ms=450,
        include_narration=True,
    )

    assert job["job_type"] == "audio_render"
    assert job["status"] == "queued"
    assert captured["script_snapshot"].startswith("INT. ROOM")
    assert "script" not in captured
    assert published == [job["job_id"]]


def test_submit_audio_render_rejects_missing_voice(monkeypatch):
    monkeypatch.setattr(project_database, "enabled", lambda: True)
    monkeypatch.setattr(user_storage, "ensure_project", lambda uid, pid: {"project_id": pid})
    monkeypatch.setattr(user_storage, "update_project", lambda *args, **kwargs: {})
    monkeypatch.setattr(audio_jobs, "get_voice", lambda voice_id: None)

    try:
        audio_jobs.submit_audio_render(
            owner_uid="firebase-user",
            project_id="movie-one",
            script="INT. ROOM - NIGHT\n\nKARTHIK\nThe signal is back.",
            assignments={},
            language="en",
            pause_ms=450,
            include_narration=True,
        )
    except audio_jobs.AudioJobError as exc:
        assert "Assign a en voice" in str(exc)
    else:
        raise AssertionError("A missing character voice was accepted")


def test_audio_render_cancel_is_an_explicit_owner_action(monkeypatch):
    job = {"job_id": "audio-job-1", "job_type": "audio_render", "status": "processing"}
    updates = {}
    monkeypatch.setattr(audio_jobs, "get_audio_render", lambda job_id, owner_uid: job)
    monkeypatch.setattr(
        project_database,
        "update_job",
        lambda job_id, values, owner_uid=None: updates.update(values) or values,
    )

    result = audio_jobs.request_cancel_audio_render("audio-job-1", "firebase-user")

    assert result["cancel_requested"] is True
    assert updates["cancel_requested_by_user"] == "firebase-user"
    assert updates["cancel_requested_at"]


def test_public_audio_job_hides_the_full_script_and_voice_assignments():
    result = audio_jobs._public_job({
        "job_id": "audio-job-2",
        "status": "processing",
        "script": "entire screenplay text",
        "assignments": {"KARTHIK": {"voices": {"en": "Anirban"}}},
    })
    assert result == {"job_id": "audio-job-2", "status": "processing"}
