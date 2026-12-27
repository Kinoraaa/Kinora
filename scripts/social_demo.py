"""Demo local del chat de amigos con cuentas de prueba (no toca data/kinora.db).

    npm run build
    python scripts/social_demo.py            # http://localhost:8020

Entrar como una cuenta de prueba (solo desde este equipo):

    http://localhost:8020/_demo/login?as=admin   moderador (KINORA_ADMINS)
    http://localhost:8020/_demo/login?as=ana     amiga del admin
    http://localhost:8020/_demo/login?as=sofi    tiene una solicitud pendiente al admin

Cada arranque crea `data/social-demo.db` desde cero y usa claves aleatorias,
así que las cookies de la demo no sirven en ningún otro servidor.
"""
from __future__ import annotations

import os
import secrets
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
DEMO_DB = ROOT / "data" / "social-demo.db"

os.environ["KINORA_DB"] = str(DEMO_DB)
os.environ["STREAM_SIGN_KEY"] = secrets.token_hex(32)
os.environ["SOCIAL_CHAT_KEY"] = secrets.token_hex(32)
os.environ["KINORA_ADMINS"] = "demo:admin"
os.environ.setdefault("PORT", "8020")

for suffix in ("", "-wal", "-shm"):
    try:
        os.remove(f"{DEMO_DB}{suffix}")
    except FileNotFoundError:
        pass

sys.path.insert(0, str(ROOT))

import server  # noqa: E402
from streams import auth_session, comments, feedback, social  # noqa: E402

PEOPLE = {
    "admin": ("Admin Kinora", "admin"),
    "ana": ("Ana", "ana"),
    "luis": ("Luis", "luis"),
    "sofi": ("Sofía", "sofi"),
    "troll": ("Troll", "troll"),
}


def _say(uid: str, to: str, text: str = "", gif: str = "", reply_to=None) -> int:
    social._FLOOD.clear()
    result = social.send(f"demo:{uid}", to, text, gif, reply_to)
    if not result.get("ok"):
        print(f"[demo] {uid} → {to}: {result}", flush=True)
        return 0
    return result["id"]


def seed() -> None:
    now = int(time.time())
    for uid, (name, username) in PEOPLE.items():
        comments.upsert_user({"id": f"demo:{uid}", "name": name, "provider": "discord", "created_at": now})
        comments.save_settings(f"demo:{uid}", {"username": username})

    for other in ("ana", "luis"):
        sent = social.send_request("demo:admin", other)
        social.respond(f"demo:{other}", sent["request"], True)
    social.send_request("demo:sofi", "admin")

    # Un anuncio público: lo ve también quien entra sin sesión.
    conn = comments._connect()
    try:
        conn.execute(
            "INSERT INTO app_download_notices (platform, message, created_at, kind, title) VALUES (?, ?, ?, ?, ?)",
            ("web", "Ya puedes chatear con tus amigos y en el chat global.", now, "changelog", "Chat de amigos"),
        )
        conn.commit()
    finally:
        conn.close()

    ana = social.friend_key("demo:ana")
    admin = social.friend_key("demo:admin")
    first = _say("ana", admin, "¡Hola! ¿Viste el estreno de anoche? 🍿")
    _say("admin", ana, "¡Sí! Estuvo buenísimo 🔥", reply_to=first)
    _say("ana", admin, "¿La vemos juntos el sábado?")
    social.react("demo:admin", first, "❤️")
    social.react("demo:ana", first, "😂")

    _say("luis", social.friend_key("demo:admin"), "Te paso la lista de series que te dije 📺")

    hello = _say("ana", "global", "¡Buenas a todos! 👋")
    _say("luis", "global", "¿Qué están viendo hoy?", reply_to=hello)
    _say("sofi", "global", "Maratón de terror 👻")
    social.react("demo:luis", hello, "👍")
    noisy = _say("troll", "global", "esto es aburrido, todos son unos pesados")
    if noisy:
        social.report("demo:ana", noisy)
        social.report("demo:luis", noisy)
    # Feedback: uno sin atender, uno respondido y uno donde la persona volvió a escribir.
    ask = lambda uid, category, message: feedback.submit(
        {"id": f"demo:{uid}", "name": PEOPLE[uid][0]}, {"category": category, "message": message}, lookup=None)[1]["id"]
    ask("sofi", "suggestion", "Me gustaría poder ordenar mi lista por año.")
    bug = ask("ana", "bug", "En mi televisor no carga el capítulo 3, se queda en negro.")
    _say("admin", f"fb:{bug}", "¡Gracias por avisar! ¿Qué televisor tienes?")
    again = ask("luis", "feedback", "¡Muy buena la página!")
    _say("admin", f"fb:{again}", "¡Gracias por tu opinión!")
    _say("luis", f"fb:{again}", "¿Van a sacar app para iPhone?")
    social._FLOOD.clear()
    print("[demo] automod:", social.send("demo:troll", "global", "entren a www.spam-gratis.com"), flush=True)
    social._FLOOD.clear()


class DemoHandler(server.Handler):
    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/_demo/login":
            if self.client_address[0] not in ("127.0.0.1", "::1"):
                return self.send_error(404)
            who = (parse_qs(url.query).get("as") or ["admin"])[0]
            if who not in PEOPLE:
                return self.send_error(404)
            user = {"id": f"demo:{who}", "name": PEOPLE[who][0], "avatar": ""}
            token = auth_session.issue_session(user, "discord")
            self.send_response(302)
            self.send_header("Set-Cookie", auth_session.cookie_header(token, secure=False))
            self.send_header("Location", "/")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return None
        return super().do_GET()


if __name__ == "__main__":
    server.load_env()
    seed()
    port = int(os.environ["PORT"])
    print(f"Demo de amigos en http://localhost:{port}  (entra con /_demo/login?as=admin)", flush=True)
    server.KinoraServer(("127.0.0.1", port), DemoHandler).serve_forever()
