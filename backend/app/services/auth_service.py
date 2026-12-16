"""Pseudonymous Magic-Link & WebAuthn Passkey authentication (zero real names or raw emails stored)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

import jwt
import psycopg
from fastapi import Cookie, Header, HTTPException, Request, Response
from psycopg.types.json import Jsonb
from webauthn import (
    base64url_to_bytes,
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.config import get_settings
from app.db import get_conn

logger = logging.getLogger("streetlight.auth")

SESSION_COOKIE_NAME = "sl_session"
JWT_ALG = "HS256"
JWT_TTL_DAYS = 14

NYC_NEIGHBORHOODS = (
    "astoria",
    "bed-stuy",
    "bushwick",
    "chinatown",
    "crown-heights",
    "flushing",
    "fort-greene",
    "greenpoint",
    "harlem",
    "inwood",
    "jackson-heights",
    "mott-haven",
    "red-hook",
    "ridgewood",
    "st-george",
    "sunnyside",
    "sunset-park",
    "woodside",
)

TRANSIT_NOUNS = (
    "beacon",
    "compass",
    "express",
    "falcon",
    "finch",
    "heron",
    "kestrel",
    "lantern",
    "mosaic",
    "owl",
    "pigeon",
    "relay",
    "signal",
    "sparrow",
    "stanchion",
    "turnstile",
)


def hash_email(raw_email: str) -> str:
    """HMAC-SHA256 peppered hash of normalized email so rainbow tables cannot reverse email_hash."""
    normalized = raw_email.strip().lower()
    if "@" not in normalized or "." not in normalized.split("@")[-1]:
        raise HTTPException(status_code=422, detail="Invalid email format")
    secret = get_settings().jwt_secret.encode("utf-8")
    return hmac.new(secret, normalized.encode("utf-8"), hashlib.sha256).hexdigest()


def generate_unique_handle(conn: psycopg.Connection) -> str:
    with conn.cursor() as cur:
        for _ in range(25):
            candidate = (
                f"{secrets.choice(NYC_NEIGHBORHOODS)}-"
                f"{secrets.choice(TRANSIT_NOUNS)}-"
                f"{secrets.randbelow(9000) + 1000}"
            )
            cur.execute("SELECT 1 FROM users WHERE handle = %(h)s", {"h": candidate})
            if cur.fetchone() is None:
                return candidate
    return f"rider-{secrets.token_hex(6)}"


def create_jwt_for_user(user_id: UUID, handle: str) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "handle": handle,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(days=JWT_TTL_DAYS)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=JWT_ALG)


def set_session_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=JWT_TTL_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=(not settings.is_dev_or_test),
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")


def issue_magic_link(
    conn: psycopg.Connection,
    email: str,
    preferred_locale: str = "en",
) -> str:
    settings = get_settings()
    e_hash = hash_email(email)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT user_id, handle, preferred_locale FROM users WHERE email_hash = %(eh)s",
            {"eh": e_hash},
        )
        user = cur.fetchone()
        if user is None:
            handle = generate_unique_handle(conn)
            cur.execute(
                """
                INSERT INTO users (handle, email_hash, preferred_locale)
                VALUES (%(h)s, %(eh)s, %(loc)s)
                RETURNING user_id, handle, preferred_locale
                """,
                {"h": handle, "eh": e_hash, "loc": preferred_locale},
            )
            user = cur.fetchone()

        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
        cur.execute(
            """
            INSERT INTO auth_magic_tokens (token_hash, user_id, expires_at)
            VALUES (%(th)s, %(uid)s, %(exp)s)
            """,
            {"th": token_hash, "uid": user["user_id"], "exp": expires_at},
        )
    conn.commit()
    if settings.is_dev_or_test and settings.allow_dev_magic_token:
        logger.info(
            "[DEV MAGIC LINK] url=http://localhost:3000/%s?magic_token=%s",
            preferred_locale,
            raw_token,
        )
    return raw_token


def redeem_magic_link(conn: psycopg.Connection, raw_token: str) -> dict[str, Any]:
    token_hash = hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT token_hash, user_id, expires_at, consumed_at
            FROM auth_magic_tokens
            WHERE token_hash = %(th)s
            FOR UPDATE
            """,
            {"th": token_hash},
        )
        tok = cur.fetchone()
        if tok is None or tok["consumed_at"] is not None or tok["expires_at"] < now:
            raise HTTPException(status_code=401, detail="Invalid or expired magic link token")

        cur.execute(
            "UPDATE auth_magic_tokens SET consumed_at = now() WHERE token_hash = %(th)s",
            {"th": token_hash},
        )
        cur.execute(
            """
            SELECT user_id, handle, preferred_locale, trust_tier, vote_weight,
                   canary_correct, canary_total, accepted_captures, rejected_captures,
                   points_balance, points_pending
            FROM users
            WHERE user_id = %(uid)s
            """,
            {"uid": tok["user_id"]},
        )
        user = cur.fetchone()
    conn.commit()
    if user is None:
        raise HTTPException(status_code=401, detail="Account not found")
    return user


def get_current_user(
    request: Request,
    sl_session: str | None = Cookie(default=None),
    authorization: str | None = Header(default=None),
    x_requested_with: str | None = Header(default=None),
) -> dict[str, Any]:
    token: str | None = None
    using_cookie = False
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif sl_session:
        token = sl_session
        using_cookie = True

    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")

    # Enforce custom header on cookie-authenticated mutations to defeat cross-subdomain form CSRF
    if using_cookie and request.method in ("POST", "PUT", "PATCH", "DELETE"):
        if x_requested_with != "Streetlight":
            raise HTTPException(status_code=403, detail="Missing CSRF protection header")

    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[JWT_ALG])
        uid = UUID(payload["sub"])
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired session") from exc

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT user_id, handle, preferred_locale, trust_tier, vote_weight,
                       canary_correct, canary_total, accepted_captures, rejected_captures,
                       points_balance, points_pending, shadowbanned
                FROM users
                WHERE user_id = %(uid)s
                """,
                {"uid": uid},
            )
            user = cur.fetchone()
    if user is None:
        raise HTTPException(status_code=401, detail="Session user no longer exists")
    return user


def begin_passkey_registration(conn: psycopg.Connection, preferred_locale: str = "en") -> dict[str, Any]:
    """Generate WebAuthn registration challenge WITHOUT pre-creating unverified users rows."""
    settings = get_settings()
    candidate_handle = generate_unique_handle(conn)
    provisional_uid = uuid4()

    options = generate_registration_options(
        rp_id=settings.webauthn_rp_id,
        rp_name=settings.webauthn_rp_name,
        user_id=str(provisional_uid).encode("utf-8"),
        user_name=candidate_handle,
        user_display_name=candidate_handle,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
    )
    opts_dict = json.loads(options_to_json(options))
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO auth_webauthn_challenges (
              challenge, user_id, handle_hint, preferred_locale, flow, expires_at
            )
            VALUES (%(ch)s, NULL, %(hh)s, %(loc)s, 'register', %(exp)s)
            """,
            {
                "ch": opts_dict["challenge"],
                "hh": candidate_handle,
                "loc": preferred_locale,
                "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
            },
        )
    conn.commit()
    return {"options": opts_dict, "handle": candidate_handle}


def finish_passkey_registration(conn: psycopg.Connection, credential: dict[str, Any], challenge: str) -> dict[str, Any]:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT challenge, handle_hint, preferred_locale, expires_at
            FROM auth_webauthn_challenges
            WHERE challenge = %(ch)s AND flow = 'register'
            FOR UPDATE
            """,
            {"ch": challenge},
        )
        ch_row = cur.fetchone()
        if ch_row is None or ch_row["expires_at"] < now:
            raise HTTPException(status_code=401, detail="Expired or invalid WebAuthn registration challenge")

        try:
            verification = verify_registration_response(
                credential=credential,
                expected_challenge=base64url_to_bytes(challenge),
                expected_rp_id=settings.webauthn_rp_id,
                expected_origin=settings.webauthn_origin,
            )
        except Exception as exc:
            raise HTTPException(status_code=401, detail="WebAuthn registration verification failed") from exc

        cred_meta = {
            "credential_id": credential.get("id"),
            "public_key_b64": verification.credential_public_key.hex(),
            "sign_count": verification.sign_count,
        }
        cur.execute("DELETE FROM auth_webauthn_challenges WHERE challenge = %(ch)s", {"ch": challenge})

        handle = ch_row["handle_hint"] or generate_unique_handle(conn)
        cur.execute("SELECT 1 FROM users WHERE handle = %(h)s", {"h": handle})
        if cur.fetchone() is not None:
            handle = generate_unique_handle(conn)

        cur.execute(
            """
            INSERT INTO users (handle, preferred_locale, passkey_credential)
            VALUES (%(h)s, %(loc)s, %(cred)s)
            RETURNING user_id, handle, preferred_locale, trust_tier, vote_weight,
                      canary_correct, canary_total, accepted_captures, rejected_captures,
                      points_balance, points_pending
            """,
            {
                "h": handle,
                "loc": ch_row["preferred_locale"] or "en",
                "cred": Jsonb(cred_meta),
            },
        )
        user = cur.fetchone()
    conn.commit()
    return user


def begin_passkey_login(conn: psycopg.Connection, handle: str) -> dict[str, Any]:
    settings = get_settings()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT user_id, handle, passkey_credential FROM users WHERE handle = %(h)s",
            {"h": handle.strip().lower()},
        )
        user = cur.fetchone()
        if user is None or not user["passkey_credential"]:
            raise HTTPException(status_code=404, detail="No passkey registered for handle")
        cred_id = user["passkey_credential"]["credential_id"]
        options = generate_authentication_options(
            rp_id=settings.webauthn_rp_id,
            allow_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(cred_id))],
            user_verification=UserVerificationRequirement.PREFERRED,
        )
        opts_dict = json.loads(options_to_json(options))
        cur.execute(
            """
            INSERT INTO auth_webauthn_challenges (challenge, user_id, handle_hint, flow, expires_at)
            VALUES (%(ch)s, %(uid)s, %(hh)s, 'authenticate', %(exp)s)
            """,
            {
                "ch": opts_dict["challenge"],
                "uid": user["user_id"],
                "hh": user["handle"],
                "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
            },
        )
    conn.commit()
    return {"options": opts_dict}


def finish_passkey_login(conn: psycopg.Connection, credential: dict[str, Any], challenge: str) -> dict[str, Any]:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT challenge, user_id, expires_at
            FROM auth_webauthn_challenges
            WHERE challenge = %(ch)s AND flow = 'authenticate'
            FOR UPDATE
            """,
            {"ch": challenge},
        )
        ch_row = cur.fetchone()
        if ch_row is None or ch_row["expires_at"] < now:
            raise HTTPException(status_code=401, detail="Expired or invalid WebAuthn authentication challenge")

        cur.execute(
            """
            SELECT user_id, handle, passkey_credential, preferred_locale, trust_tier, vote_weight,
                   canary_correct, canary_total, accepted_captures, rejected_captures,
                   points_balance, points_pending
            FROM users WHERE user_id = %(uid)s
            FOR UPDATE
            """,
            {"uid": ch_row["user_id"]},
        )
        user = cur.fetchone()
        if user is None or not user["passkey_credential"]:
            raise HTTPException(status_code=401, detail="Passkey credential missing")
        pmeta = user["passkey_credential"]
        try:
            verification = verify_authentication_response(
                credential=credential,
                expected_challenge=base64url_to_bytes(challenge),
                expected_rp_id=settings.webauthn_rp_id,
                expected_origin=settings.webauthn_origin,
                credential_public_key=bytes.fromhex(pmeta["public_key_b64"]),
                credential_current_sign_count=int(pmeta.get("sign_count", 0)),
            )
        except Exception as exc:
            raise HTTPException(status_code=401, detail="WebAuthn authentication failed") from exc

        pmeta["sign_count"] = verification.new_sign_count
        cur.execute("DELETE FROM auth_webauthn_challenges WHERE challenge = %(ch)s", {"ch": challenge})
        cur.execute(
            "UPDATE users SET passkey_credential = %(cred)s, updated_at = now() WHERE user_id = %(uid)s",
            {"cred": Jsonb(pmeta), "uid": user["user_id"]},
        )
    conn.commit()
    return user
