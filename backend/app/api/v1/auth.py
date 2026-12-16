from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Response

from app.config import get_settings
from app.db import get_conn
from app.models.schemas import (
    LocaleUpdateRequest,
    MagicLinkRequest,
    MagicLinkResponse,
    MagicLinkVerifyRequest,
    PasskeyLoginOptionsRequest,
    PasskeyVerifyRequest,
    UserOut,
)
from app.services.auth_service import (
    begin_passkey_login,
    begin_passkey_registration,
    clear_session_cookie,
    create_jwt_for_user,
    finish_passkey_login,
    finish_passkey_registration,
    get_current_user,
    issue_magic_link,
    redeem_magic_link,
    set_session_cookie,
)

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/magic-link", response_model=MagicLinkResponse)
def post_magic_link(req: MagicLinkRequest) -> MagicLinkResponse:
    settings = get_settings()
    with get_conn() as conn:
        raw_token = issue_magic_link(conn, req.email, req.preferred_locale)
    return MagicLinkResponse(
        status="sent",
        dev_token=(
            raw_token
            if (settings.is_dev_or_test and settings.allow_dev_magic_token)
            else None
        ),
    )


@router.post("/verify")
def post_verify_magic_link(req: MagicLinkVerifyRequest, response: Response) -> dict[str, Any]:
    with get_conn() as conn:
        user = redeem_magic_link(conn, req.token)
    jwt_tok = create_jwt_for_user(user["user_id"], user["handle"])
    set_session_cookie(response, jwt_tok)
    return {
        "user": UserOut.model_validate(user).model_dump(mode="json"),
        "access_token": jwt_tok,
    }


@router.get("/me", response_model=UserOut)
def get_me(user: dict[str, Any] = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(user)


@router.patch("/locale", response_model=UserOut)
def patch_locale(
    req: LocaleUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> UserOut:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE users
                SET preferred_locale = %(loc)s, updated_at = now()
                WHERE user_id = %(uid)s
                RETURNING user_id, handle, preferred_locale, trust_tier, vote_weight,
                          canary_correct, canary_total, accepted_captures, rejected_captures,
                          points_balance, points_pending
                """,
                {"loc": req.preferred_locale, "uid": user["user_id"]},
            )
            updated = cur.fetchone()
        conn.commit()
    return UserOut.model_validate(updated)


@router.post("/logout")
def post_logout(
    response: Response,
    _user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, str]:
    clear_session_cookie(response)
    return {"status": "logged_out"}


@router.post("/passkey/register/options")
def post_passkey_register_options(preferred_locale: str = "en") -> dict[str, Any]:
    loc = "es" if preferred_locale == "es" else "en"
    with get_conn() as conn:
        return begin_passkey_registration(conn, preferred_locale=loc)


@router.post("/passkey/register/verify")
def post_passkey_register_verify(req: PasskeyVerifyRequest, response: Response) -> dict[str, Any]:
    with get_conn() as conn:
        user = finish_passkey_registration(conn, req.credential, req.challenge)
    jwt_tok = create_jwt_for_user(user["user_id"], user["handle"])
    set_session_cookie(response, jwt_tok)
    return {"user": UserOut.model_validate(user).model_dump(mode="json"), "access_token": jwt_tok}


@router.post("/passkey/login/options")
def post_passkey_login_options(req: PasskeyLoginOptionsRequest) -> dict[str, Any]:
    with get_conn() as conn:
        return begin_passkey_login(conn, req.handle)


@router.post("/passkey/login/verify")
def post_passkey_login_verify(req: PasskeyVerifyRequest, response: Response) -> dict[str, Any]:
    with get_conn() as conn:
        user = finish_passkey_login(conn, req.credential, req.challenge)
    jwt_tok = create_jwt_for_user(user["user_id"], user["handle"])
    set_session_cookie(response, jwt_tok)
    return {"user": UserOut.model_validate(user).model_dump(mode="json"), "access_token": jwt_tok}
