"""Vinculación de la sesión de Kinora con una instancia de escritorio."""

import hashlib
import hmac
import json
import re
import secrets
import time
from contextlib import closing

from streams.auth_session import issue_session
from streams.comments import _connect, session_epoch

TTL = 300
MAX_ATTEMPTS = 5
MAX_PENDING = 1024
_ID = re.compile(r"[0-9a-f]{32}")
_PROOF = re.compile(r"[0-9a-f]{64}")
_CODE = re.compile(r"[0-9]{6}")


def _text(body, key):
    value = body.get(key)
    return value if isinstance(value, str) else ""


def start(body):
    proof_hash = _text(body, "proof_hash")
    if not _PROOF.fullmatch(proof_hash):
        return 400, {"ok": False, "error": "invalid_request"}
    request_id = secrets.token_hex(16)
    code = f"{secrets.randbelow(1_000_000):06d}"
    now = int(time.time())
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM desktop_signins WHERE expires_at <= ?", (now,))
        if conn.execute("SELECT COUNT(*) FROM desktop_signins").fetchone()[0] >= MAX_PENDING:
            return 503, {"ok": False, "error": "unavailable"}
        conn.execute(
            "INSERT INTO desktop_signins (id, proof_hash, code, expires_at) VALUES (?, ?, ?, ?)",
            (request_id, proof_hash, code, now + TTL),
        )
    return 200, {"ok": True, "id": request_id, "code": code, "expires_in": TTL}


def approve(body, user):
    request_id, code = _text(body, "id"), _text(body, "code")
    if not _ID.fullmatch(request_id) or not _CODE.fullmatch(code):
        return 400, {"ok": False, "error": "invalid_request"}
    approval = json.dumps(user)
    now = int(time.time())
    with closing(_connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT code, attempts, approval FROM desktop_signins WHERE id = ? AND expires_at > ?",
            (request_id, now),
        ).fetchone()
        if not row or row["approval"] or row["attempts"] >= MAX_ATTEMPTS:
            return 410, {"ok": False, "error": "expired"}
        if not hmac.compare_digest(row["code"], code):
            conn.execute("UPDATE desktop_signins SET attempts = attempts + 1 WHERE id = ?", (request_id,))
            return 400, {"ok": False, "error": "invalid_code"}
        conn.execute("UPDATE desktop_signins SET approval = ? WHERE id = ?", (approval, request_id))
    return 200, {"ok": True}


def redeem(body):
    request_id, proof = _text(body, "id"), _text(body, "proof")
    if not _ID.fullmatch(request_id) or not _PROOF.fullmatch(proof):
        return 400, {"ok": False, "error": "invalid_request"}, None
    proof_hash = hashlib.sha256(proof.encode("ascii")).hexdigest()
    now = int(time.time())
    # El sondeo pendiente es de solo lectura. Solo el canje confirmado bloquea la fila.
    with closing(_connect()) as conn:
        row = conn.execute(
            "SELECT proof_hash, attempts, approval FROM desktop_signins WHERE id = ? AND expires_at > ?",
            (request_id, now),
        ).fetchone()
        if not row or not hmac.compare_digest(row["proof_hash"], proof_hash):
            return 404, {"ok": False, "error": "not_found"}, None
        if row["attempts"] >= MAX_ATTEMPTS:
            return 410, {"ok": False, "error": "expired"}, None
        if not row["approval"]:
            return 202, {"ok": True, "pending": True}, None
        with conn:
            removed = conn.execute(
                "DELETE FROM desktop_signins WHERE id = ? AND expires_at > ?",
                (request_id, int(time.time())),
            ).rowcount
        if not removed:
            return 410, {"ok": False, "error": "expired"}, None
    user = json.loads(row["approval"])
    epoch = user["session_epoch"]
    if session_epoch(user["id"]) != epoch:
        return 410, {"ok": False, "error": "expired"}, None
    return 200, {"ok": True}, issue_session(user, user["provider"], epoch=epoch)
