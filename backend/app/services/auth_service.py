import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.models.user import PasswordResetToken, RefreshToken, User
from app.schemas.auth import AuthResponse, TokenPair, UserCreate, UserRead
from app.services.audit_service import record_audit_log


class AuthService:
    """Authentication and token lifecycle service."""

    @staticmethod
    async def register(db: AsyncSession, payload: UserCreate) -> AuthResponse:
        existing = await db.scalar(select(User).where(User.email == payload.email.lower()))
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists.",
            )

        user = User(
            email=payload.email.lower(),
            hashed_password=hash_password(payload.password),
            full_name=payload.full_name.strip(),
            role="engineer",
            is_active=True,
        )
        db.add(user)
        await db.flush()

        tokens = await AuthService._issue_token_pair(db, user)
        await record_audit_log(
            db,
            user_id=user.id,
            action="USER_REGISTERED",
            resource_type="user",
            resource_id=user.id,
            details=f"Registered engineer account {user.email}",
        )
        await db.commit()
        await db.refresh(user)
        return AuthResponse(user=UserRead.model_validate(user), tokens=tokens)

    @staticmethod
    async def login(db: AsyncSession, email: str, password: str) -> AuthResponse:
        user = await db.scalar(select(User).where(User.email == email.lower()))
        if not user or not verify_password(password, user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account is deactivated.",
            )

        tokens = await AuthService._issue_token_pair(db, user)
        await record_audit_log(
            db,
            user_id=user.id,
            action="USER_LOGIN",
            resource_type="user",
            resource_id=user.id,
            details="Authenticated via JWT login",
        )
        await db.commit()
        return AuthResponse(user=UserRead.model_validate(user), tokens=tokens)

    @staticmethod
    async def refresh_access_token(db: AsyncSession, refresh_token: str) -> str:
        try:
            payload = decode_token(refresh_token, expected_type="refresh")
        except jwt.PyJWTError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired refresh token.",
            ) from exc

        jti = payload.get("jti")
        user_id = payload.get("sub")
        token_row = await db.scalar(
            select(RefreshToken).where(
                RefreshToken.token_jti == jti,
                RefreshToken.user_id == user_id,
                RefreshToken.revoked.is_(False),
            )
        )
        if not token_row:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh token has been revoked or does not exist.",
            )

        expires_at = token_row.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at < datetime.now(timezone.utc):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh token expired.",
            )

        user = await db.get(User, user_id)
        if not user or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User inactive or not found.",
            )
        return create_access_token(user.id, extra={"role": user.role})

    @staticmethod
    async def logout(db: AsyncSession, refresh_token: str | None) -> None:
        if not refresh_token:
            return
        try:
            payload = decode_token(refresh_token, expected_type="refresh")
            jti = payload.get("jti")
        except jwt.PyJWTError:
            return

        token_row = await db.scalar(select(RefreshToken).where(RefreshToken.token_jti == jti))
        if token_row:
            token_row.revoked = True
            await db.commit()

    @staticmethod
    async def request_password_reset(db: AsyncSession, email: str) -> str:
        user = await db.scalar(select(User).where(User.email == email.lower()))
        if not user:
            return "If an account exists for that email, reset instructions have been generated."
        reset_code = secrets.token_urlsafe(24)
        token_row = PasswordResetToken(
            user_id=user.id,
            token=reset_code,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            used=False,
        )
        db.add(token_row)
        await db.commit()
        return "Password reset token issued. Check configured notification channel."

    @staticmethod
    async def reset_password(db: AsyncSession, token: str, new_password: str) -> None:
        token_row = await db.scalar(
            select(PasswordResetToken).where(
                PasswordResetToken.token == token,
                PasswordResetToken.used.is_(False),
            )
        )
        if not token_row:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or already used reset token.",
            )
        expires_at = token_row.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at < datetime.now(timezone.utc):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Reset token expired.",
            )
        user = await db.get(User, token_row.user_id)
        if not user:
            raise HTTPException(status_code=404, detail="User not found.")

        user.hashed_password = hash_password(new_password)
        token_row.used = True
        await db.commit()

    @staticmethod
    async def _issue_token_pair(db: AsyncSession, user: User) -> TokenPair:
        access = create_access_token(user.id, extra={"role": user.role})
        refresh, jti, expires = create_refresh_token(user.id)
        db.add(
            RefreshToken(
                user_id=user.id,
                token_jti=jti,
                expires_at=expires,
                revoked=False,
                created_at=datetime.now(timezone.utc),
            )
        )
        return TokenPair(access_token=access, refresh_token=refresh)
