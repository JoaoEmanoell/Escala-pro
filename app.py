import os
import secrets
import hmac
import json
import sqlite3
import datetime as dt

from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from database import connection, init
from security import (
    hashpw,
    verify_password,
    is_login_blocked,
    is_ip_blocked,
    register_failed_login,
    clear_login_attempts,
    cleanup_login_attempts,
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


MAX_BODY_SIZE = 100000

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript"),
    "/style.css": ("style.css", "text/css"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}


def get_actions():
    return {
        "employee": save_employee,
        "deactivate": toggle_employee,
        "absence": save_absence,
        "remove_absence": remove_absence,
        "holiday": save_holiday,
        "remove_holiday": remove_holiday,
        "generate": generate_schedule,
        "regenerate": generate_schedule,
        "shift": update_schedule,
        "notes": update_schedule,
        "lock": update_schedule,
        "authorize_off": authorize_off,
        "user": save_user,
    }


class Handler(BaseHTTPRequestHandler):

    server_version = "EscalaPro"
    sys_version = ""
    timeout = 20

    def send(self, status, data, typ="application/json", headers=()):
        if isinstance(data, str):
            data = data.encode("utf-8")

        self.send_response(status)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self'; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "frame-ancestors 'none'",
        )

        for key, value in headers:
            self.send_header(key, value)

        self.end_headers()
        self.wfile.write(data)

    def reply(self, data, status=200, headers=()):
        self.send(
            status,
            json.dumps(data, ensure_ascii=False),
            "application/json; charset=utf-8",
            headers,
        )

    def database_error(self, error):
        if isinstance(error, sqlite3.IntegrityError):
            return self.reply(
                {"error": "Conflito de integridade"},
                409,
            )

        code = getattr(error, "sqlite_errorcode", 0)

        if (code & 255) in (
            sqlite3.SQLITE_BUSY,
            sqlite3.SQLITE_LOCKED,
        ):
            return self.reply(
                {"error": "Banco ocupado. Tente novamente."},
                503,
                headers=[("Retry-After", "2")],
            )

        return self.reply(
            {"error": "Erro interno no banco"},
            500,
        )

    def auth(self, c):
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        session = cookie.get("session")
        token = session.value if session else ""

        if not token:
            return None, ""

        user = c.execute(
            """
            SELECT u.*
            FROM users u
            JOIN sessions s ON s.uid = u.id
            WHERE s.token = ?
            AND s.expires > ?
            """,
            (
                token,
                dt.datetime.now(dt.timezone.utc).isoformat(),
            ),
        ).fetchone()

        return user, token

    def session_cookie(self, token, clear=False):
        value = (
            f"session={token}; HttpOnly; "
            "SameSite=Strict; Path=/"
        )

        if clear:
            value += "; Max-Age=0"

        if os.getenv("HTTPS") == "1":
            value += "; Secure"

        return [("Set-Cookie", value)]

    def get_month(self, query):
        month = parse_qs(
            query,
            keep_blank_values=True,
        ).get(
            "month",
            [dt.date.today().strftime("%Y-%m")],
        )[0]

        try:
            if len(month) != 7 or month[4] != "-":
                raise ValueError

            date = dt.date.fromisoformat(month + "-01")

            if date.isoformat()[:7] != month:
                raise ValueError

        except ValueError:
            raise ValueError("Mês inválido") from None

        return month

    def do_GET(self):
        try:
            url = urlsplit(self.path)
            path = url.path

            if path in STATIC_FILES:
                filename, content_type = STATIC_FILES[path]

                file = (
                    Path(__file__).parent
                    / "static"
                    / filename
                )

                if not file.is_file():
                    return self.reply(
                        {"error": "Arquivo não encontrado"},
                        404,
                    )

                return self.send(
                    200,
                    file.read_bytes(),
                    content_type,
                )

            with connection() as c:
                c.execute("BEGIN")

                user, token = self.auth(c)

                if not user:
                    status = 401
                    data = {"error": "Entre no sistema"}

                elif path == "/api/me":
                    status = 200
                    data = {
                        "name": user["name"],
                        "role": user["role"],
                        "csrf": token,
                    }

                elif path in ("/api/data", "/api/export"):
                    month = self.get_month(url.query)
                    data = snapshot(c, month)
                    status = 200

                else:
                    status = 404
                    data = {"error": "Não encontrado"}

            if status == 200 and path == "/api/export":
                workbook = export_excel(data)

                return self.send(
                    200,
                    workbook,
                    "application/vnd.openxmlformats-"
                    "officedocument.spreadsheetml.sheet",
                    [
                        (
                            "Content-Disposition",
                            f"attachment; filename=escala-{month}.xlsx",
                        )
                    ],
                )

            return self.reply(data, status)

        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

        except ValueError as error:
            self.reply({"error": str(error)}, 400)

        except sqlite3.Error as error:
            self.database_error(error)

        except Exception:
            self.reply({"error": "Erro interno"}, 500)

    def login(self, c, data):
        username = data.get("name")
        password = data.get("password")
        ip = self.client_address[0]

        if (
            not isinstance(username, str)
            or not isinstance(password, str)
            or not username.strip()
            or not password
            or len(username) > 200
            or len(password) > 1024
        ):
            return 400, {"error": "Credenciais inválidas"}, []

        if (
            is_login_blocked(c, username, ip)
            or is_ip_blocked(c, ip)
        ):
            return (
                429,
                {
                    "error": (
                        "Muitas tentativas de login. "
                        "Tente novamente em 15 minutos."
                    )
                },
                [],
            )

        user = c.execute(
            "SELECT * FROM users WHERE name=?",
            (username,),
        ).fetchone()

        if user:
            valid = verify_password(
                password,
                user["password"],
            )
        else:
            hashpw(password, "0" * 32)
            valid = False

        if not valid:
            register_failed_login(c, username, ip)

            return (
                401,
                {"error": "Credenciais inválidas"},
                [],
            )

        clear_login_attempts(c, username, ip)
        cleanup_login_attempts(c)

        now = dt.datetime.now(dt.timezone.utc)

        c.execute(
            "DELETE FROM sessions WHERE expires <= ?",
            (now.isoformat(),),
        )

        token = secrets.token_urlsafe(32)

        expires = (
            now + dt.timedelta(hours=12)
        ).isoformat()

        c.execute(
            """
            INSERT INTO sessions(token, uid, expires)
            VALUES (?, ?, ?)
            """,
            (token, user["id"], expires),
        )

        return 200, {"ok": True}, self.session_cookie(token)

    def process_action(self, c, action, data):
        if action == "login":
            return self.login(c, data)

        user, token = self.auth(c)
        csrf = self.headers.get("X-CSRF", "")

        if (
            not user
            or not hmac.compare_digest(
                token.encode("utf-8"),
                csrf.encode("utf-8"),
            )
        ):
            return 403, {"error": "Sessão inválida"}, []

        if action == "logout":
            c.execute(
                "DELETE FROM sessions WHERE token=?",
                (token,),
            )

            return (
                200,
                {"ok": True},
                self.session_cookie("", clear=True),
            )

        if user["role"] not in ("admin", "editor"):
            return 403, {"error": "Somente leitura"}, []

        if action == "authorize_off" and user["role"] != "admin":
            return (
                403,
                {
                    "error": (
                        "Somente o administrador "
                        "pode autorizar folgas."
                    )
                },
                [],
            )

        if action == "user" and user["role"] != "admin":
            return (
                403,
                {"error": "Somente o administrador"},
                [],
            )

        handler = get_actions().get(action)

        if handler is None:
            return 404, {"error": "Ação desconhecida"}, []

        handler(c, data, user, action)

        return 200, {"ok": True}, []

    def do_POST(self):
        try:
            url = urlsplit(self.path)

            if not url.path.startswith("/api/"):
                return self.reply(
                    {"error": "Não encontrado"},
                    404,
                )

            action = url.path.removeprefix("/api/")

            if self.headers.get("Transfer-Encoding"):
                return self.reply(
                    {"error": "Formato de transferência inválido"},
                    400,
                )

            lengths = self.headers.get_all("Content-Length", [])

            if len(lengths) != 1:
                return self.reply(
                    {"error": "Content-Length inválido"},
                    400,
                )

            try:
                size = int(lengths[0])
            except ValueError:
                return self.reply(
                    {"error": "Content-Length inválido"},
                    400,
                )

            if size <= 0:
                return self.reply(
                    {"error": "Corpo da requisição inválido"},
                    400,
                )

            if size > MAX_BODY_SIZE:
                return self.reply(
                    {"error": "Limite excedido"},
                    413,
                )

            if self.headers.get_content_type() != "application/json":
                return self.reply(
                    {"error": "Formato não suportado"},
                    415,
                )

            raw = self.rfile.read(size)

            if len(raw) != size:
                return self.reply(
                    {"error": "Requisição incompleta"},
                    400,
                )

            try:
                data = json.loads(raw.decode("utf-8"))
            except (ValueError, RecursionError):
                return self.reply(
                    {"error": "JSON inválido"},
                    400,
                )

            if not isinstance(data, dict):
                return self.reply(
                    {"error": "Objeto JSON obrigatório"},
                    400,
                )

            with connection() as c:
                c.execute("BEGIN IMMEDIATE")

                status, result, headers = self.process_action(
                    c,
                    action,
                    data,
                )

                c.commit()

            return self.reply(result, status, headers)

        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

        except TimeoutError:
            self.close_connection = True
            self.reply({"error": "Tempo limite excedido"}, 408)

        except ValueError as error:
            self.reply({"error": str(error)}, 400)

        except KeyError:
            self.reply(
                {"error": "Dados obrigatórios ausentes"},
                400,
            )

        except sqlite3.Error as error:
            self.database_error(error)

        except Exception:
            self.reply({"error": "Erro interno"}, 500)


if __name__ == "__main__":
    init()

    ThreadingHTTPServer(
        ("0.0.0.0", int(os.getenv("PORT", "8000"))),
        Handler,
    ).serve_forever()
