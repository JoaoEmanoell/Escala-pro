import secrets
import hashlib
import datetime as dt


MAX_LOGIN_ATTEMPTS = 5
LOGIN_BLOCK_MINUTES = 15


def hashpw(p, s=None):
    s = s or secrets.token_hex(16)
    return (
        s
        + ":"
        + hashlib.pbkdf2_hmac("sha256", p.encode(),
                              bytes.fromhex(s), 600000).hex()
    )


def is_login_blocked(c, username, ip):
    now = dt.datetime.now(dt.timezone.utc)

    attempt = c.execute(
        """
        SELECT blocked_until
        FROM login_attempts
        WHERE username = ? AND ip = ?
        """,
        (username, ip),
    ).fetchone()

    if not attempt or not attempt["blocked_until"]:
        return False

    blocked_until = dt.datetime.fromisoformat(
        attempt["blocked_until"]
    )

    return blocked_until > now


def register_failed_login(c, username, ip):
    now = dt.datetime.now(dt.timezone.utc)
    cutoff = now - dt.timedelta(minutes=LOGIN_BLOCK_MINUTES)

    c.execute(
        """
        INSERT INTO login_attempts (
            username, ip, attempts, blocked_until, updated_at
        )
        VALUES (?, ?, 1, NULL, ?)
        ON CONFLICT(username, ip) DO UPDATE SET
            attempts = CASE
                WHEN login_attempts.updated_at <= ?
                THEN 1
                ELSE login_attempts.attempts + 1
            END,
            updated_at = excluded.updated_at,
            blocked_until = NULL
        WHERE login_attempts.blocked_until IS NULL
           OR login_attempts.blocked_until <= ?
        """,
        (username, ip, now.isoformat(),
         cutoff.isoformat(), now.isoformat()),
    )

    blocked_until = now + dt.timedelta(
        minutes=LOGIN_BLOCK_MINUTES
    )

    c.execute(
        """
        UPDATE login_attempts
        SET blocked_until = ?
        WHERE username = ?
        AND ip = ?
        AND attempts >= ?
        AND blocked_until IS NULL
        """,
        (
            blocked_until.isoformat(),
            username,
            ip,
            MAX_LOGIN_ATTEMPTS,
        ),
    )


def clear_login_attempts(c, username, ip):
    c.execute(
        """
        DELETE FROM login_attempts
        WHERE username = ? AND ip = ?
        """,
        (username, ip),
    )
