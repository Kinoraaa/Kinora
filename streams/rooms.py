"""
Salas privadas efímeras (sin DB, sin WebSockets).

Presencia por heartbeat HTTP:
  - Solo host (≤1): expira en SOLO_TTL (10 min) desde creación o desde quedarse solo
  - ≥2 usuarios: sin límite corto (ACTIVE_TTL, default 4h)
  - 0 usuarios: se quema el link (0 minutos extra)

Link corto: /sala/{room_id}?e={exp}&s={mac}
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from typing import Any, Dict, Optional, Tuple

_KEY_RAW = (os.environ.get("ROOM_SIGN_KEY") or os.environ.get("STREAM_SIGN_KEY") or "").strip()
if not _KEY_RAW:
    _KEY_RAW = secrets.token_hex(32)
_KEY = _KEY_RAW.encode("utf-8")

# Solo 1 persona (host o último que queda): 10 min
_SOLO_TTL = int(os.environ.get("ROOM_SOLO_TTL_SEC", "600"))
# 2+ personas: ventana larga (no “infinito” por seguridad)
_ACTIVE_TTL = int(os.environ.get("ROOM_ACTIVE_TTL_SEC", str(4 * 3600)))
# Sin heartbeat se considera ausente
_PRESENCE_STALE = int(os.environ.get("ROOM_PRESENCE_STALE_SEC", "45"))
_MAX_PARTICIPANTS = int(os.environ.get("ROOM_MAX_PARTICIPANTS", "8"))
# Compat
_ROOM_TTL = int(os.environ.get("ROOM_TTL_SEC", str(_SOLO_TTL)))

_STORE: Dict[str, Dict[str, Any]] = {}
_STORE_LOCK = threading.Lock()

# Códigos de invitación: XXXX (búsqueda) + secreto que nunca llega aquí. El
# navegador deriva del secreto un verificador y la clave que envuelve la clave
# E2EE de la sala; el servidor solo guarda el hash del verificador y el sobre.
_CODES: Dict[str, Dict[str, Any]] = {}
_CODE_LOOKUP = re.compile(r"^[A-HJ-NP-Z2-9]{4}$")
_CODE_VERIFIER = re.compile(r"^[A-Za-z0-9_-]{43}$")
_CODE_BLOB = re.compile(r"^[A-Za-z0-9_-]{40,160}$")
_CODE_TRIES = 8


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode((s + "=" * (-len(s) % 4)).encode("ascii"))


def _mac_raw(msg: str) -> str:
    dig = hmac.new(_KEY, msg.encode("utf-8"), hashlib.sha256).digest()
    return _b64e(dig[:12])


def _mac_payload(payload_b64: str) -> str:
    dig = hmac.new(_KEY, payload_b64.encode("ascii"), hashlib.sha256).digest()
    return _b64e(dig[:16])


def _new_room_id() -> str:
    return secrets.token_urlsafe(6).replace("-", "x").replace("_", "y")[:10]


def _short_sig(body: Dict[str, Any]) -> str:
    """Firma ESTABLE (sin exp): el exp solo viaja en query y se valida en store."""
    rid = body.get("rid")
    return _mac_raw(
        f"{rid}|{body.get('id')}|{body.get('media')}|"
        f"{body.get('season') or 0}|{body.get('episode') or 0}|{body.get('iat') or 0}"
    )


def _path_for(body: Dict[str, Any]) -> str:
    rid = body.get("rid")
    exp = int(body.get("exp") or 0)
    return f"/sala/{rid}?e={exp}&s={_short_sig(body)}"


def _live_sessions(body: Dict[str, Any], now: Optional[int] = None) -> Dict[str, float]:
    """session_id → last_seen (solo no stale)."""
    now = now or time.time()
    raw = body.get("sessions") or {}
    live = {}
    for sid, ts in list(raw.items()):
        try:
            tsv = float(ts)
        except (TypeError, ValueError):
            continue
        if now - tsv <= _PRESENCE_STALE:
            live[sid] = tsv
    return live


def _apply_presence_policy(body: Dict[str, Any], *, force_burn: bool = False) -> Dict[str, Any]:
    """
    Ajusta exp / burned según nº de sesiones vivas.
    """
    now = int(time.time())
    if body.get("burned") or force_burn:
        body["burned"] = True
        body["exp"] = min(int(body.get("exp") or now), now)
        return body

    live = _live_sessions(body, now)
    body["sessions"] = {k: v for k, v in (body.get("sessions") or {}).items() if k in live}
    n = len(live)
    body["presence"] = n

    if n == 0:
        body["solo_since"] = None
        empty_since = body.get("empty_since") or now
        body["empty_since"] = empty_since
        # Tras haber tenido gente: gracia 60s (reload) y se quema
        if body.get("had_multi"):
            grace = 60
            body["exp"] = int(empty_since) + grace
            body["ttl_mode"] = "empty"
            if now >= int(empty_since) + grace:
                body["burned"] = True
                body["exp"] = now
                print(f"[rooms] BURN empty-after-guests rid={body.get('rid')}", flush=True)
            return body
        # Nunca hubo 2+: mantener ventana solo desde iat (link de invitación)
        iat = int(body.get("iat") or now)
        body["exp"] = iat + _SOLO_TTL
        body["ttl_mode"] = "solo"
        if now >= body["exp"]:
            body["burned"] = True
            print(f"[rooms] BURN solo-timeout rid={body.get('rid')}", flush=True)
        return body

    body["empty_since"] = None

    if n == 1:
        # Una sola persona: 10 min desde que quedó solo
        solo_since = body.get("solo_since")
        if not solo_since:
            solo_since = now
            body["solo_since"] = solo_since
        new_exp = int(solo_since) + _SOLO_TTL
        body["exp"] = new_exp
        body["ttl_mode"] = "solo"
        return body

    # ≥2: sin límite corto
    body["solo_since"] = None
    body["had_multi"] = True
    new_exp = now + _ACTIVE_TTL
    body["exp"] = new_exp
    body["ttl_mode"] = "active"
    return body


def _purge() -> None:
    now = int(time.time())
    with_dead = []
    for k, v in list(_STORE.items()):
        # Reevaluar stale → posible burn
        try:
            _apply_presence_policy(v)
        except Exception:
            pass
        if v.get("burned") or int(v.get("exp") or 0) < now - 60:
            with_dead.append(k)
    for k in with_dead:
        _STORE.pop(k, None)
    for code, entry in list(_CODES.items()):
        if entry["rid"] not in _STORE:
            _CODES.pop(code, None)


def create_room(
    *,
    tmdb_id: str,
    media: str = "movie",
    season: int = 0,
    episode: int = 0,
    title: str = "",
    host_name: str = "",
    host_session: str = "",
    ttl: Optional[int] = None,
) -> Dict[str, Any]:
    # Al crear: solo host → 10 min
    ttl = int(ttl or _SOLO_TTL)
    ttl = max(120, min(ttl, _ACTIVE_TTL))
    now = int(time.time())
    exp = now + ttl
    room_id = _new_room_id()
    media = "tv" if (media or "").lower() in ("tv", "serie", "series", "anime") else "movie"
    host_session = (host_session or secrets.token_urlsafe(8))[:32]

    body: Dict[str, Any] = {
        "v": 3,
        "rid": room_id,
        "id": str(tmdb_id).strip(),
        "media": media,
        "season": int(season or 0) or None,
        "episode": int(episode or 0) or None,
        "title": (title or "")[:120],
        "host": (host_name or "")[:40],
        "host_session": host_session,
        # Quien la creó, para siempre: `host_session` pasa a otra persona si se va.
        "creator_session": host_session,
        "iat": now,
        "exp": exp,
        "max": _MAX_PARTICIPANTS,
        "solo_since": now,
        "ttl_mode": "solo",
        "burned": False,
        # sessions vacías hasta el primer heartbeat (el link vive SOLO_TTL desde iat)
        "sessions": {},
        "presence": 0,
    }

    with _STORE_LOCK:
        _purge()
        _STORE[room_id] = body

    return {
        "ok": True,
        "room_id": room_id,
        "token": _short_sig(body),
        "exp": exp,
        "path": _path_for(body),
        "expires_at": exp,
        "expires_in": ttl,
        "max_participants": _MAX_PARTICIPANTS,
        "session_id": host_session,
        "presence": 1,
        "ttl_mode": "solo",
        "solo_ttl_sec": _SOLO_TTL,
        "watch": {
            "id": body["id"],
            "media": body["media"],
            "season": body["season"],
            "episode": body["episode"],
            "title": body["title"],
        },
        "private": True,
    }


def verify_token(token: str, room_id: str = "", exp_hint: int = 0) -> Tuple[bool, Dict[str, Any], str]:
    token = (token or "").strip()
    room_id = (room_id or "").strip()
    if not token:
        return False, {}, "invalid_token"

    # Legacy largo
    if "." in token and len(token) > 40:
        try:
            payload_b64, sig = token.rsplit(".", 1)
            expect = _mac_payload(payload_b64)
            if not hmac.compare_digest(expect, sig):
                return False, {}, "bad_signature"
            body = json.loads(_b64d(payload_b64).decode("utf-8"))
        except Exception:
            return False, {}, "invalid_token"
        if int(body.get("exp") or 0) < int(time.time()):
            return False, body, "expired"
        return True, body, ""

    if not room_id:
        return False, {}, "missing_room_id"

    with _STORE_LOCK:
        _purge()
        body = _STORE.get(room_id)
        if not body:
            return False, {}, "room_not_in_memory"
        if body.get("burned"):
            return False, body, "burned"
        expect = _short_sig(body)
        if not hmac.compare_digest(expect, token):
            return False, {}, "bad_signature"
        body = _apply_presence_policy(body)
        if body.get("burned"):
            return False, body, "burned"
        if int(body.get("exp") or 0) < int(time.time()):
            body["burned"] = True
            return False, body, "expired"
        _STORE[room_id] = body
        return True, body, ""


def _verifier_hash(verifier: str) -> str:
    return hashlib.sha256(verifier.encode("ascii")).hexdigest()


def register_code(room_id: Any, token: Any, code: Any, verifier: Any, blob: Any) -> Dict[str, Any]:
    room_id = str(room_id or "").strip()
    code = str(code or "").strip().upper()
    verifier = str(verifier or "").strip()
    blob = str(blob or "").strip()
    if not (_CODE_LOOKUP.match(code) and _CODE_VERIFIER.match(verifier) and _CODE_BLOB.match(blob)):
        return {"ok": False, "error": "bad_request"}
    ok, _body, err = verify_token(str(token or ""), room_id=room_id)
    if not ok:
        return {"ok": False, "error": err or "invalid"}
    with _STORE_LOCK:
        body = _STORE.get(room_id)
        if not body:
            return {"ok": False, "error": "room_not_in_memory"}
        taken = _CODES.get(code)
        if taken and taken["rid"] != room_id:
            return {"ok": False, "error": "code_taken"}
        if body.get("code") and body["code"] != code:
            _CODES.pop(body["code"], None)
        _CODES[code] = {"rid": room_id, "verifier": _verifier_hash(verifier), "blob": blob, "tries": 0}
        body["code"] = code
    return {"ok": True, "code": code}


def join_by_code(code: Any, verifier: Any) -> Dict[str, Any]:
    code = str(code or "").strip().upper()
    verifier = str(verifier or "").strip()
    if not (_CODE_LOOKUP.match(code) and _CODE_VERIFIER.match(verifier)):
        return {"ok": False, "error": "bad_code"}
    with _STORE_LOCK:
        _purge()
        entry = _CODES.get(code)
        body = _STORE.get(entry["rid"]) if entry else None
        if not entry or not body or body.get("burned"):
            return {"ok": False, "error": "bad_code"}
        if entry["tries"] >= _CODE_TRIES:
            return {"ok": False, "error": "locked"}
        if not hmac.compare_digest(entry["verifier"], _verifier_hash(verifier)):
            entry["tries"] += 1
            return {"ok": False, "error": "bad_code"}
        return {"ok": True, "room_id": body["rid"], "path": _path_for(body), "blob": entry["blob"]}


def heartbeat(
    *,
    room_id: str,
    token: str,
    session_id: str,
    action: str = "ping",
    user_id: str = "",
) -> Dict[str, Any]:
    """
    action: join | ping | leave | close (solo el host: quema la sala)
    """
    room_id = (room_id or "").strip()
    session_id = (session_id or secrets.token_urlsafe(8))[:32]
    action = (action or "ping").lower().strip()

    ok, body, err = verify_token(token, room_id=room_id)
    if not ok:
        # Una sala cerrada por el host o ya purgada también se reporta como
        # quemada: el invitado tiene que ver el aviso, no un error mudo.
        return {
            "ok": False,
            "error": err or "invalid",
            "burned": err in ("burned", "expired", "room_not_in_memory"),
        }

    with _STORE_LOCK:
        stored = _STORE.get(room_id) or body

        # Cerrar la sala (botón de salida del panel): solo el host que la creó.
        if action == "close":
            host = stored.get("host_session")
            if host and session_id != host:
                return {"ok": False, "error": "not_host"}
            stored = _apply_presence_policy(stored, force_burn=True)
            _STORE[room_id] = stored
            return {
                "ok": False,
                "error": "burned",
                "burned": True,
                "closed": True,
                "presence": 0,
                "session_id": session_id,
            }

        sessions = dict(stored.get("sessions") or {})
        now = time.time()

        if action == "leave":
            sessions.pop(session_id, None)
            if stored.get("host_session") == session_id:
                live = _live_sessions({"sessions": sessions})
                if live:
                    stored["host_session"] = min(live, key=live.get)
        else:
            # join / ping
            if len(sessions) >= _MAX_PARTICIPANTS and session_id not in sessions:
                return {
                    "ok": False,
                    "error": "room_full",
                    "presence": len(_live_sessions(stored)),
                }
            sessions[session_id] = now
            if user_id:
                stored["accounts"] = {**(stored.get("accounts") or {}), session_id: str(user_id)}

        stored["sessions"] = sessions
        accounts = {sid: uid for sid, uid in (stored.get("accounts") or {}).items() if sid in sessions}
        stored["accounts"] = accounts
        # Si pasa de 1→2, limpia solo_since dentro de policy
        if action == "leave" or len(_live_sessions(stored)) <= 1:
            # policy pondrá solo_since si n==1
            pass
        stored = _apply_presence_policy(stored)
        _STORE[room_id] = stored
        body = stored
        live = _live_sessions(stored)
        full_house = (
            [accounts[sid] for sid in live if sid in accounts]
            if action != "leave" and len(live) >= int(stored.get("max") or _MAX_PARTICIPANTS) else []
        )

    if body.get("burned"):
        return {
            "ok": False,
            "error": "burned",
            "burned": True,
            "presence": 0,
            "session_id": session_id,
        }

    return {
        "ok": True,
        "room_id": room_id,
        "session_id": session_id,
        "presence": int(body.get("presence") or 0),
        "ttl_mode": body.get("ttl_mode") or "solo",
        "expires_at": body.get("exp"),
        "expires_in": max(0, int(body.get("exp") or 0) - int(time.time())),
        "solo_ttl_sec": _SOLO_TTL,
        "burned": False,
        "token": _short_sig(body),
        "path": _path_for(body),
        # Uso interno (server.py lo retira): cuentas presentes cuando la sala se llenó.
        "full_house": full_house,
    }


def is_creator(room_id: Any, session_id: Any) -> bool:
    """¿Esa sesión es la que recibió quien creó la sala? Las del chat llegan en minúsculas."""
    wanted, session = str(room_id or "").lower(), str(session_id or "")
    if not wanted or not session:
        return False
    with _STORE_LOCK:
        for rid, body in _STORE.items():
            if rid.lower() == wanted:
                return hmac.compare_digest(str(body.get("creator_session") or "").encode(), session.encode())
    return False


def public_view(body: Dict[str, Any]) -> Dict[str, Any]:
    rid = body.get("rid")
    return {
        "ok": True,
        "room_id": rid,
        "token": _short_sig(body),
        "exp": body.get("exp"),
        "path": _path_for(body),
        "expires_at": body.get("exp"),
        "expires_in": max(0, int(body.get("exp") or 0) - int(time.time())),
        "max_participants": body.get("max") or _MAX_PARTICIPANTS,
        "private": True,
        "presence": int(body.get("presence") or len(_live_sessions(body))),
        "ttl_mode": body.get("ttl_mode") or "solo",
        "solo_ttl_sec": _SOLO_TTL,
        "burned": bool(body.get("burned")),
        "watch": {
            "id": body.get("id"),
            "media": body.get("media") or "movie",
            "season": body.get("season"),
            "episode": body.get("episode"),
            "title": body.get("title") or "",
        },
        "host": body.get("host") or "",
    }
