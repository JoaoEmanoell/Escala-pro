import secrets
import hashlib
import hmac
import datetime as dt


HASH_ITERATIONS = 600000
SALT_BYTES = 16

MAX_LOGIN_ATTEMPTS = 5
LOGIN_BLOCK_MINUTES = 15

MAX_IP_ATTEMPTS = 30
LOGIN_RETENTION_HOURS = 24


def utc_now():
    return dt.datetime.now(dt.timezone.utc)


def hashpw(p, s=None):
    if not isinstance(p, str):
        raise ValueError("Senha inválida")

    s = s or secrets.token_hex(SALT_BYTES)

    salt = bytes.fromhex(s)

    if len(salt) != SALT_BYTES:
        raise ValueError("Salt inválido")

    digest = hashlib.pbkdf2_hmac(
        "sha256",
        p.encode("utf-8"),
        salt,
        HASH_ITERATIONS,
    ).hex()

    return f"{s}:{digest}"


def verify_password(password, stored_hash):
    if not isinstance(password, str):
        return False

    if not isinstance(stored_hash, str):
        return False

    try:
        salt, digest = stored_hash.split(":")

        if len(salt) != 32 or len(digest) != 64:
            return False

        bytes.fromhex(digest)

        calculated = hashpw(password, salt)

        return hmac.compare_digest(
            stored_hash,
            calculated,
        )

    except (ValueError, TypeError):
        return False


def cleanup_login_attempts(c, now=None):
    now = now or utc_now()

    cutoff = now - dt.timedelta(
        hours=LOGIN_RETENTION_HOURS
    )

    c.execute(
        """
        DELETE FROM login_attempts
        WHERE updated_at <= ?
        AND (
            blocked_until IS NULL
            OR blocked_until <= ?
        )
        """,
        (
            cutoff.isoformat(),
            now.isoformat(),
        ),
    )


def is_login_blocked(c, username, ip):
    now = utc_now()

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

    try:
        blocked_until = dt.datetime.fromisoformat(
            attempt["blocked_until"]
        )

        if blocked_until.tzinfo is None:
            return True

        return blocked_until > now

    except (ValueError, TypeError):
        return True


def is_ip_blocked(c, ip):
    now = utc_now()

    cutoff = now - dt.timedelta(
        minutes=LOGIN_BLOCK_MINUTES
    )

    result = c.execute(
        """
        SELECT COALESCE(SUM(attempts), 0) AS total
        FROM login_attempts
        WHERE ip = ?
        AND updated_at > ?
        """,
        (
            ip,
            cutoff.isoformat(),
        ),
    ).fetchone()

    return result["total"] >= MAX_IP_ATTEMPTS


def register_failed_login(c, username, ip):
    now = utc_now()

    cutoff = now - dt.timedelta(
        minutes=LOGIN_BLOCK_MINUTES
    )

    blocked_until = now + dt.timedelta(
        minutes=LOGIN_BLOCK_MINUTES
    )

    cleanup_login_attempts(c, now)

    c.execute(
        """
        INSERT INTO login_attempts (
            username,
            ip,
            attempts,
            blocked_until,
            updated_at
        )
        VALUES (?, ?, 1, NULL, ?)

        ON CONFLICT(username, ip) DO UPDATE SET
            attempts = CASE
                WHEN login_attempts.updated_at <= ?
                THEN 1

                WHEN login_attempts.blocked_until IS NOT NULL
                AND login_attempts.blocked_until <= ?
                THEN 1

                ELSE login_attempts.attempts + 1
            END,

            updated_at = excluded.updated_at,
            blocked_until = NULL

        WHERE login_attempts.blocked_until IS NULL
        OR login_attempts.blocked_until <= ?
        """,
        (
            username,
            ip,
            now.isoformat(),
            cutoff.isoformat(),
            now.isoformat(),
            now.isoformat(),
        ),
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
