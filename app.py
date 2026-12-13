import os
import secrets
import hmac
import json
import sqlite3
import datetime as dt
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from http.cookies import SimpleCookie
from pathlib import Path

from database import connection, init
from security import (
    hashpw,
    is_login_blocked,
    register_failed_login,
    clear_login_attempts,
)
from schedule import snapshot
from exports import export_excel
from actions import (
    save_employee,
    toggle_employee,
    save_absence,
    remove_absence,
    save_holiday,
    remove_holiday,
    generate_schedule,
    update_schedule,
    authorize_off,
    save_user,
)


class Handler(BaseHTTPRequestHandler):
    def send(self, status, data, typ="application/json", headers=()):
        if isinstance(data, str):
            data = data.encode()
        self.send_response(status)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self'; "
            "frame-ancestors 'none'",
        )
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def reply(self, data, status=200, headers=()):
        self.send(
            status,
            json.dumps(data, ensure_ascii=False),
            "application/json; charset=utf-8",
            headers,
        )

    def auth(self, c):
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        t = cookie.get("session")
        token = t.value if t else ""
        u = c.execute(
            """
            SELECT u.*
            FROM users u
            JOIN sessions s ON s.uid = u.id
            WHERE s.token = ?
            AND s.expires > ?
            """,
            (token, dt.datetime.now(dt.timezone.utc).isoformat()),
        ).fetchone()
        return u, token

    def do_GET(self):
        from urllib.parse import urlsplit, parse_qs

        url = urlsplit(self.path)
        path = url.path
        if path in ("/", "/app.js", "/style.css", "/favicon.svg"):
            f = {
                "/": "index.html",
                "/app.js": "app.js",
                "/style.css": "style.css",
                "/favicon.svg": "favicon.svg",
            }[path]
            self.send(
                200,
                (Path(__file__).parent / "static" / f).read_bytes(),
                {
                    "/favicon.svg": "image/svg+xml",
                    "/": "text/html; charset=utf-8",
                    "/app.js": "application/javascript",
                    "/style.css": "text/css",
                }[path],
            )
            return
        try:
            with connection() as c:
                u, t = self.auth(c)
                if not u:
                    return self.reply({"error": "Entre no sistema"}, 401)
                if path == "/api/me":
                    return self.reply(
                        dict(
                            name=u["name"],
                            role=u["role"],
                            csrf=t,
                        )
                    )
                m = parse_qs(url.query).get(
                    "month", [dt.date.today().strftime("%Y-%m")]
                )[0]
                data = snapshot(c, m)
                if path == "/api/data":
                    return self.reply(data)
                if path == "/api/export":
                    workbook = export_excel(data)
                    return self.send(
                        200,
                        workbook,
                        "application/vnd.openxmlformats-"
                        "officedocument.spreadsheetml.sheet",
                        [
                            (
                                "Content-Disposition",
                                "attachment; "
                                f"filename=escala-{m}.xlsx",
                            )
                        ],
                    )
                self.reply({"error": "Não encontrado"}, 404)
        except Exception as e:
            self.reply({"error": str(e)}, 400)

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            if n > 100000:
                return self.reply({"error": "Limite excedido"}, 413)
            x = json.loads(self.rfile.read(n))
            action = self.path.removeprefix("/api/")
            with connection() as c:
                if action == "login":
                    username = x.get("name")
                    password = x.get("password")
                    ip = self.client_address[0]

                    if (
                        not isinstance(username, str)
                        or not isinstance(password, str)
                        or not username.strip()
                        or not password
                    ):
                        return self.reply(
                            {"error": "Credenciais inválidas"},
                            400,
                        )

                    c.execute("BEGIN IMMEDIATE")

                    if is_login_blocked(c, username, ip):
                        return self.reply(
                            {
                                "error": (
                                    "Muitas tentativas de login. "
                                    "Tente novamente em 15 minutos."
                                )
                            },
                            429,
                        )

                    u = c.execute(
                        "SELECT * FROM users WHERE name=?",
                        (username,),
                    ).fetchone()
                    if not u or not hmac.compare_digest(
                        u["password"],
                        hashpw(password, u["password"].split(":")[0]),
                    ):
                        register_failed_login(c, username, ip)

                        return self.reply(
                            {"error": "Credenciais inválidas"},
                            401,
                        )

                    clear_login_attempts(c, username, ip)

                    t = secrets.token_urlsafe(32)
                    c.execute(
                        "INSERT INTO sessions VALUES(?,?,?)",
                        (
                            t,
                            u["id"],
                            (
                                dt.datetime.now(dt.timezone.utc)
                                + dt.timedelta(hours=12)
                            ).isoformat(),
                        ),
                    )
                    return self.reply(
                        {"ok": True},
                        headers=[
                            (
                                "Set-Cookie",
                                "session="
                                + t
                                + "; HttpOnly; SameSite=Strict; Path=/"
                                + (
                                    "; Secure"
                                    if os.getenv("HTTPS") == "1"
                                    else ""
                                ),
                            )
                        ],
                    )
                u, t = self.auth(c)
                if not u or not hmac.compare_digest(
                    t,
                    self.headers.get("X-CSRF", ""),
                ):
                    return self.reply(
                        {"error": "Sessão inválida"},
                        403,
                    )
                if action == "logout":
                    c.execute("DELETE FROM sessions WHERE token=?", (t,))
                    return self.reply(
                        {"ok": True},
                        headers=[
                            (
                                "Set-Cookie",
                                "session=; Max-Age=0; Path=/",
                            )
                        ],
                    )
                if u["role"] == "viewer":
                    return self.reply({"error": "Somente leitura"}, 403)
                if action == 'employee':
                    save_employee(c, x, u, action)
                elif action == 'deactivate':
                    toggle_employee(c, x, u, action)
                elif action == 'absence':
                    save_absence(c, x, u, action)
                elif action == 'remove_absence':
                    remove_absence(c, x, u, action)
                elif action == 'holiday':
                    save_holiday(c, x, u, action)
                elif action == 'remove_holiday':
                    remove_holiday(c, x, u, action)
                elif action in ('generate', 'regenerate'):
                    generate_schedule(c, x, u, action)
                elif action in ('shift', 'notes', 'lock'):
                    update_schedule(c, x, u, action)

                elif action == 'authorize_off':
                    if u["role"] != "admin":
                        return self.reply(
                            {
                                "error": (
                                    "Somente o administrador "
                                    "pode autorizar folgas."
                                )
                            },
                            403,
                        )

                    authorize_off(c, x, u, action)

                elif action == 'user':
                    save_user(c, x, u, action)
                else:
                    raise ValueError("Ação desconhecida")
                self.reply({"ok": True})
        except (ValueError, KeyError, sqlite3.Error) as e:
            self.reply({"error": str(e)}, 400)
        except Exception:
            self.reply({"error": "Erro interno"}, 500)

        except Exception:
            self.reply({"error": "Erro interno"}, 500)

        except Exception:
            self.reply({"error": "Erro interno"}, 500)


if __name__ == "__main__":
    init()
    ThreadingHTTPServer(
        ("0.0.0.0", int(os.getenv("PORT", "8000"))), Handler
    ).serve_forever()
