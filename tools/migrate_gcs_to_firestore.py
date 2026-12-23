"""One-time migration from legacy user-scoped GCS JSON manifests into Firestore.

Usage:
  STUDIOVOICE_DATABASE_BACKEND=firestore GOOGLE_CLOUD_PROJECT=... \
  STUDIOVOICE_GCS_BUCKET=... python tools/migrate_gcs_to_firestore.py --uid FIREBASE_UID

Large media bytes remain in Cloud Storage; project/media/character metadata and
attached screenplay text move into Firestore. Safe to rerun: existing records are
skipped and reported.
"""
from __future__ import annotations

import argparse
import json
import os
from typing import Any

from google.cloud import storage

from backend.app import project_database


def _text(bucket, object_name: str) -> str:
    blob = bucket.blob(object_name)
    return blob.download_as_text() if blob.exists() else ""


def migrate_user(uid: str) -> dict[str, int]:
    if not project_database.enabled():
        raise RuntimeError("Set STUDIOVOICE_DATABASE_BACKEND=firestore before running migration.")
    bucket_name = os.environ["STUDIOVOICE_GCS_BUCKET"]
    client = storage.Client(project=os.environ.get("GOOGLE_CLOUD_PROJECT"))
    bucket = client.bucket(bucket_name)
    prefix = f"studiovoice/users/{uid}/projects/"
    projects = 0
    media = 0
    characters = 0
    jobs = 0
    skipped = 0
    errors = 0

    project_docs: dict[str, dict[str, Any]] = {}
    for blob in bucket.list_blobs(prefix=prefix):
        if blob.name.endswith("/project.json"):
            try:
                document = json.loads(blob.download_as_text())
                project_id = str(document.get("project_id") or blob.name.split("/projects/", 1)[1].split("/", 1)[0])
                document["project_id"] = project_id
                document["user_id"] = uid
                project_docs[project_id] = document
            except Exception as exc:
                print(f"ERROR project manifest {blob.name}: {exc}")
                errors += 1

    for project_id, document in project_docs.items():
        try:
            existing = project_database.get_project(uid, project_id)
            if existing:
                # Preserve a user's newer Firestore edits if migration has already run.
                skipped += 1
                continue
            project_database.create_project(document)
            projects += 1
        except Exception as exc:
            print(f"ERROR project {project_id}: {exc}")
            errors += 1

    for project_id in project_docs:
        project_prefix = f"{prefix}{project_id}/"
        for blob in bucket.list_blobs(prefix=project_prefix):
            if "/media/" in blob.name and blob.name.endswith(".json") and "/upload_sessions/" not in blob.name:
                try:
                    record = json.loads(blob.download_as_text())
                    asset_id = str(record.get("asset_id", ""))
                    if not asset_id:
                        skipped += 1
                        continue
                    existing = project_database.get_media(uid, project_id, asset_id)
                    if existing:
                        skipped += 1
                        continue
                    record["user_id"] = uid
                    script_object = record.get("script_object")
                    if script_object and not record.get("script_text"):
                        record["script_text"] = _text(bucket, script_object)
                    project_database.record_asset_usage(uid, project_id, int(record.get("size_bytes", 0)))
                    project_database.create_media(uid, project_id, record)
                    media += 1
                except Exception as exc:
                    print(f"ERROR media manifest {blob.name}: {exc}")
                    errors += 1
            if "/characters/" in blob.name and blob.name.endswith("/character.json"):
                try:
                    record = json.loads(blob.download_as_text())
                    record["user_id"] = uid
                    character_id = str(record.get("character_id") or blob.name.split("/characters/", 1)[1].split("/", 1)[0])
                    if project_database.get_character(uid, project_id, character_id):
                        skipped += 1
                        continue
                    record["character_id"] = character_id
                    project_database.save_character(uid, project_id, record)
                    characters += 1
                except Exception as exc:
                    print(f"ERROR character manifest {blob.name}: {exc}")
                    errors += 1

    # Migrate older durable job manifests where ownership can be established.
    for blob in bucket.list_blobs(prefix="studiovoice/jobs/"):
        if not blob.name.endswith(".json"):
            continue
        try:
            document = json.loads(blob.download_as_text())
            if document.get("owner_uid") != uid:
                continue
            job_id = str(document.get("job_id", ""))
            if not job_id or project_database.get_job(job_id, owner_uid=uid):
                skipped += 1
                continue
            project_database.create_job(document)
            jobs += 1
        except Exception as exc:
            print(f"ERROR job manifest {blob.name}: {exc}")
            errors += 1

    return {
        "projects": projects,
        "media": media,
        "characters": characters,
        "jobs": jobs,
        "skipped": skipped,
        "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--uid", required=True, help="Firebase Authentication UID of the account to migrate")
    args = parser.parse_args()
    result = migrate_user(args.uid)
    print(json.dumps(result, indent=2))
    if result["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
