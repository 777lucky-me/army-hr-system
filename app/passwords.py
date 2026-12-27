"""로컬 계정 비밀번호 해시·검증 (PBKDF2-HMAC-SHA256 + 랜덤 솔트).

auth.py 와 db.py(총관리자 계정 동기화)가 함께 사용하므로 순환 임포트가 없는 별도 모듈로 둔다.
저장 형식: pbkdf2_sha256$<iterations>$<salt_hex>$<hash_hex>
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

PBKDF2_ITERATIONS = 200_000
PASSWORD_MIN_LEN = 6
PASSWORD_MAX_LEN = 128


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    """`pbkdf2_sha256$<iterations>$<salt_hex>$<hash_hex>` 형식으로 저장."""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${dk.hex()}"


def is_valid_hash(stored: str | None) -> bool:
    if not stored or not isinstance(stored, str):
        return False
    parts = stored.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        int(parts[1])
        bytes.fromhex(parts[2])
        bytes.fromhex(parts[3])
    except (ValueError, TypeError):
        return False
    return True


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algo, iters, salt_hex, hash_hex = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except (ValueError, TypeError):
        return False


def password_fingerprint(password: str) -> str:
    """환경변수 ADMIN_PASSWORD 가 바뀌었는지 비교하기 위한 단방향 지문."""
    return hashlib.sha256(("admin-env:" + password).encode("utf-8")).hexdigest()
