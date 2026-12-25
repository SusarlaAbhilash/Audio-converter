"""On-demand Compute Engine renderer VM status, start, and stop controls."""
from __future__ import annotations

import os
from typing import Any

import httpx


class RendererControlError(RuntimeError):
    """Raised when the on-demand renderer VM cannot be queried or controlled."""


def _config() -> dict[str, str]:
    project = (
        os.environ.get("STUDIOVOICE_RENDERER_PROJECT")
        or os.environ.get("GOOGLE_CLOUD_PROJECT")
        or ""
    ).strip()
    zone = os.environ.get("STUDIOVOICE_RENDERER_ZONE", "").strip()
    instance = os.environ.get("STUDIOVOICE_RENDERER_INSTANCE", "").strip()
    return {"project": project, "zone": zone, "instance": instance}


def _access_token() -> str:
    import google.auth
    from google.auth.transport.requests import Request as GoogleAuthRequest

    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    if not credentials.valid or not credentials.token:
        credentials.refresh(GoogleAuthRequest())
    return str(credentials.token)


def _instance_url(cfg: dict[str, str], action: str = "") -> str:
    base = (
        f"https://compute.googleapis.com/compute/v1/projects/{cfg['project']}"
        f"/zones/{cfg['zone']}/instances/{cfg['instance']}"
    )
    return f"{base}/{action}" if action else base


def get_renderer_status() -> dict[str, Any]:
    cfg = _config()
    if not (cfg["project"] and cfg["zone"] and cfg["instance"]):
        return {
            "configured": False,
            "instance": cfg["instance"] or None,
            "zone": cfg["zone"] or None,
            "status": "UNAVAILABLE",
        }
    try:
        token = _access_token()
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(
                _instance_url(cfg),
                headers={"Authorization": f"Bearer {token}"},
            )
        if resp.status_code >= 400:
            raise RendererControlError(f"Compute Engine returned HTTP {resp.status_code}.")
        data = resp.json()
        return {
            "configured": True,
            "instance": cfg["instance"],
            "zone": cfg["zone"],
            "status": str(data.get("status") or "UNKNOWN"),
            "machine_type": str(data.get("machineType", "")).rsplit("/", 1)[-1],
        }
    except RendererControlError:
        raise
    except Exception as exc:
        raise RendererControlError(f"Could not read renderer status: {exc}") from exc


def control_renderer(action: str) -> dict[str, Any]:
    if action not in {"start", "stop"}:
        raise RendererControlError("Unsupported renderer action.")
    cfg = _config()
    if not (cfg["project"] and cfg["zone"] and cfg["instance"]):
        raise RendererControlError("On-demand renderer VM is not configured on this server.")
    try:
        token = _access_token()
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                _instance_url(cfg, action),
                headers={"Authorization": f"Bearer {token}"},
            )
        if resp.status_code >= 400:
            raise RendererControlError(f"Compute Engine {action} returned HTTP {resp.status_code}.")
        status = get_renderer_status()
        status["requested_action"] = action
        return status
    except RendererControlError:
        raise
    except Exception as exc:
        raise RendererControlError(f"Could not {action} renderer VM: {exc}") from exc
