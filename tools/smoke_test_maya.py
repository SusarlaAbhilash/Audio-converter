"""Backward-compatible entry point for the former Maya acceptance test name."""
from smoke_test_local_tts import main

if __name__ == "__main__":
    raise SystemExit(main())
