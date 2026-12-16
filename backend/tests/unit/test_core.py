import uuid

import jwt
import pytest

from app.core import crypto
from app.core.ids import uuid7
from app.core.logging import redact_processor
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    verify_password,
)
from app.schemas.profile import PreferencesUpdate
from app.services.storage import LocalStorage


def test_password_hashing() -> None:
    h = hash_password("a long passphrase")
    assert h.startswith("$argon2id$")
    assert verify_password(h, "a long passphrase")
    assert not verify_password(h, "wrong")
    assert not verify_password("not-a-hash", "x")


def test_access_token_roundtrip_and_type_check() -> None:
    uid = uuid.uuid4()
    token, ttl = create_access_token(uid)
    assert decode_access_token(token) == uid and ttl == 900
    from app.core.config import get_settings

    forged = jwt.encode({"sub": str(uid), "type": "refresh", "exp": 9999999999},
                        get_settings().jwt_secret.get_secret_value(), "HS256")
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(forged)
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(jwt.encode({"sub": str(uid), "type": "access", "exp": 9999999999},
                                       "another-secret-that-is-long-enough-xx", "HS256"))


def test_refresh_tokens_store_only_hash() -> None:
    raw, digest = new_refresh_token()
    assert digest == hash_refresh_token(raw) and raw not in digest and len(digest) == 64


def test_encryption_roundtrip_is_not_plaintext() -> None:
    token = crypto.encrypt("+1 555 0100")
    assert "555" not in token
    assert crypto.decrypt(token) == "+1 555 0100"


def test_uuid7_is_version_7_and_ordered() -> None:
    ids = [uuid7() for _ in range(50)]
    assert all(i.version == 7 for i in ids)
    assert [i.int >> 80 for i in ids] == sorted(i.int >> 80 for i in ids)


def test_log_redaction() -> None:
    event = redact_processor(None, "info", {
        "event": "x", "password": "p", "nested": {"token": "t", "ok": 1}, "items": [{"phone": "1"}]
    })
    assert event["password"] == "[REDACTED]"
    assert event["nested"] == {"token": "[REDACTED]", "ok": 1}
    assert event["items"] == [{"phone": "[REDACTED]"}]


async def test_local_storage_refuses_path_escape(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = LocalStorage(str(tmp_path))
    await store.put("users/a/file.txt", b"hi", "text/plain")
    assert await store.get("users/a/file.txt") == b"hi"
    with pytest.raises(ValueError):
        await store.put("../../etc/evil", b"x", "text/plain")


def test_score_weights_must_sum_to_one() -> None:
    good = {"skills": 0.3, "experience": 0.25, "responsibilities": 0.2, "education": 0.1,
            "location": 0.1, "industry": 0.05}
    assert PreferencesUpdate(score_weights=good).score_weights == good
    with pytest.raises(ValueError):
        PreferencesUpdate(score_weights={**good, "skills": 0.5})
    with pytest.raises(ValueError):
        PreferencesUpdate(score_weights={"skills": 1.0})


def test_preferences_cannot_change_automation_mode() -> None:
    with pytest.raises(ValueError):
        PreferencesUpdate.model_validate({"automation_mode": "autonomous"})


async def test_local_storage_encrypts_files_at_rest(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = LocalStorage(str(tmp_path))
    await store.put("users/a/cv.txt", b"PLAINTEXT-RESUME", "text/plain")
    on_disk = (tmp_path / "users/a/cv.txt").read_bytes()
    assert b"PLAINTEXT-RESUME" not in on_disk
    assert await store.get("users/a/cv.txt") == b"PLAINTEXT-RESUME"


def test_settings_refuse_placeholder_and_malformed_secrets() -> None:
    import pytest
    from cryptography.fernet import Fernet
    from pydantic import ValidationError

    from app.core.config import Settings

    good = {"jwt_secret": "s" * 48, "encryption_keys": Fernet.generate_key().decode()}
    Settings(**good)  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="ENCRYPTION_KEYS"):
        Settings(**{**good, "encryption_keys": "change-me"})  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(**{**good,  # type: ignore[arg-type]
                    "jwt_secret": "change-me-to-a-long-random-string-of-at-least-32-chars"})
    # Rotation: several valid keys pass.
    Settings(**{**good, "encryption_keys": ",".join(  # type: ignore[arg-type]
        Fernet.generate_key().decode() for _ in range(2))})
