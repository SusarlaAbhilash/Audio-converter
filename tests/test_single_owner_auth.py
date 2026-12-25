from __future__ import annotations

from backend.app.auth import make_password_hash, verify_password


def test_scrypt_password_hash_round_trip():
    encoded = make_password_hash("correct horse battery staple")
    assert encoded.startswith("scrypt$16384$8$1$")
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("wrong password", encoded)


def test_password_hash_rejects_malformed_or_unbounded_parameters():
    assert not verify_password("anything", "not-a-hash")
    assert not verify_password("anything", "scrypt$1048576$8$1$00$00")


def test_password_hash_requires_long_password():
    try:
        make_password_hash("short")
    except ValueError as exc:
        assert "12 characters" in str(exc)
    else:
        raise AssertionError("A short owner password must be rejected.")
