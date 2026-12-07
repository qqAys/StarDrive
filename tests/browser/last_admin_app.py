"""Standalone real application, seeded only with isolated synthetic accounts."""

import asyncio
import os

from app.bootstrap.env import setup_environment

setup_environment()
from fastapi import HTTPException, Request
from nicegui import app, ui
from app import globals
from app.bootstrap.app import create_app
from app.config import settings
from app.crud.user_crud import UserCRUD
from app.models.user_model import User
from sqlalchemy import select
from app.services.local_db_service import get_db_context

create_app()
ready = False


@app.on_startup
async def seed():
    global ready
    for _ in range(200):
        try:
            manager = globals.get_user_manager()
            break
        except RuntimeError:
            await asyncio.sleep(0.05)
    else:
        raise RuntimeError("Application startup did not complete")
    async with get_db_context() as session:
        for name in ("admin", "other"):
            email = f"browser-{name}@example.com"
            if (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one_or_none() is None:
                await UserCRUD.create(
                    session,
                    email=email,
                    password=os.environ["FIXTURE_PASSWORD"],
                    is_superuser=name == "admin",
                )
    await manager.initialize()
    ready = True


@app.get("/api/fixture/state")
async def state(request: Request):
    if request.headers.get("x-fixture-key") != os.environ["FIXTURE_KEY"]:
        raise HTTPException(403)
    if not ready:
        return {"ready": False}
    manager = globals.get_user_manager()
    users, _ = await manager.list_users(include_deleted=True)
    return {
        "ready": True,
        "setup_required": await manager.setup_required(),
        "users": [
            dict(
                email=u.email,
                admin=u.is_superuser,
                active=u.is_active,
                deleted=u.deleted_at is not None,
                token_version=u.token_version,
            )
            for u in users
        ],
    }


ui.run(
    host="127.0.0.1",
    port=int(os.environ["FIXTURE_PORT"]),
    show=False,
    reload=False,
    storage_secret=settings.APP_SECRET,
    language="en-US",
    show_welcome_message=False,
)
