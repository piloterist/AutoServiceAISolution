"""FastAPI application entrypoint.

Deliberately thin: configuration, logging, error handling and routers are
each defined in their own module (see app/core, app/api) so the app stays a
modular monolith rather than a single growing file.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.health import router as health_router
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.errors import (
    http_exception_handler,
    unhandled_exception_handler,
    validation_exception_handler,
)
from app.core.logging import configure_logging
from app.core.mirror import MirrorReadOnlyMiddleware
from app.core.shadow import install_outbound_guard
from app.services import (
    bay_planner_relay,
    call_transcription_relay,
    planner_match_relay,
    plate_reader,
    telephony_relay,
    yandex_relay,
)

settings = get_settings()
configure_logging(settings.log_level)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Optional module, off by default - see app/services/yandex_relay.py for
    # why this exists. Runs as a plain asyncio background task in this same
    # process; no extra service/queue/process to deploy or operate.
    if settings.mirror_mode or settings.shadow_mode:
        # Read-only copy (see app/core/mirror.py) or shadow backend (see app/core/shadow.py): no
        # background jobs at all; the shadow also blocks every outgoing request except Yandex reads.
        if settings.shadow_mode:
            install_outbound_guard()
        yield
        return

    background_task = None
    if settings.enable_yandex_relay:
        background_task = asyncio.create_task(yandex_relay.run_relay_loop())

    # Always started, unlike the Yandex relay above - whether it does
    # anything is controlled by the operator-editable TelephonySettings row
    # (Settings -> IP-телефония), not a redeploy. See services/telephony_relay.py.
    telephony_task = asyncio.create_task(telephony_relay.run_relay_loop())

    # Same always-on/settings-gated shape as telephony_task above - see
    # services/call_transcription_relay.py.
    transcription_task = asyncio.create_task(call_transcription_relay.run_relay_loop())

    # Same always-on/settings-gated shape - see services/planner_match_relay.py.
    planner_match_task = asyncio.create_task(planner_match_relay.run_relay_loop())

    # Продление записей планировщика, пока машина в боксе, и автозакрытие ошибок видеоконтроля.
    bay_planner_task = asyncio.create_task(bay_planner_relay.run_relay_loop())

    # Модели чтения номера с фото (ESP Mobile) грузим в фоне: не задерживают старт.
    warm_up_task = asyncio.create_task(asyncio.to_thread(plate_reader.warm_up))

    yield

    warm_up_task.cancel()
    if background_task is not None:
        background_task.cancel()
    telephony_task.cancel()
    transcription_task.cancel()
    planner_match_task.cancel()
    bay_planner_task.cancel()


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if settings.mirror_mode:
    app.add_middleware(MirrorReadOnlyMiddleware)

app.add_exception_handler(StarletteHTTPException, http_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(Exception, unhandled_exception_handler)

app.include_router(health_router)
app.include_router(api_router)
