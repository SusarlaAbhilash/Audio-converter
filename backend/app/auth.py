"""Firebase ID-token verification for user-scoped StudioVoice data."""
from __future__ import annotations

import os
from typing import Any

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

bearer = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> dict[str, Any]:
    """Return the verified Firebase identity; never trust a caller-supplied UID."""
    if os.environ.get("STUDIOVOICE_AUTH_DISABLED", "").lower() == "true":
        return {
            "uid": os.environ.get("STUDIOVOICE_DEV_UID", "local-development-user"),
            "email": "local@studiovoice.invalid",
            "name": "Local Developer",
            "auth_provider": "development",
        }

    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Sign in to access your StudioVoice projects and media.")
    token = credentials.credentials
    if not token or len(token) > 16_384:
        raise HTTPException(status_code=401, detail="Invalid authentication token.")

    try:
        import firebase_admin
        from firebase_admin import auth, credentials as firebase_credentials

        project_id = (
            os.environ.get("FIREBASE_PROJECT_ID")
            or os.environ.get("GOOGLE_CLOUD_PROJECT")
            or os.environ.get("GCP_PROJECT_ID")
        )
        if not project_id:
            raise RuntimeError("FIREBASE_PROJECT_ID or GOOGLE_CLOUD_PROJECT must be configured.")

        try:
            app = firebase_admin.get_app()
        except ValueError:
            app = firebase_admin.initialize_app(
                firebase_credentials.ApplicationDefault(),
                options={"projectId": project_id},
            )
        decoded = auth.verify_id_token(token, app=app, check_revoked=True)
        uid = str(decoded.get("uid", ""))
        if not uid:
            raise ValueError("Verified Firebase token has no UID.")
        return {
            "uid": uid,
            "email": decoded.get("email", ""),
            "name": decoded.get("name", ""),
            "picture": decoded.get("picture", ""),
            "auth_provider": decoded.get("firebase", {}).get("sign_in_provider", ""),
        }
    except HTTPException:
        raise
    except Exception as exc:
        # Keep implementation details out of the client response.
        raise HTTPException(
            status_code=401,
            detail="Your sign-in session is invalid or expired. Sign in again.",
        ) from exc
