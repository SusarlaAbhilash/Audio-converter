#!/usr/bin/env python3
"""Generate a scrypt hash for the StudioVoice single-owner password secret."""
from __future__ import annotations

import getpass
import sys
from pathlib import Path

# Make the repository root importable when this file is executed by path.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app.auth import make_password_hash


def main() -> None:
    password = getpass.getpass("New StudioVoice owner password (12+ characters): ")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match.")
    try:
        print(make_password_hash(password))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
