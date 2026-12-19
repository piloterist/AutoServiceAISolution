"""Local mirror mode (see Settings.mirror_mode): the site is a read-only copy.

Only the login (it just checks the password) may use a non-reading HTTP method; everything else that
would change data answers 423. Reads are untouched.
"""

import json
from pathlib import Path

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

READ_METHODS = {"GET", "HEAD", "OPTIONS"}
ALLOWED_WRITES = {"/api/v1/auth/login"}
MESSAGE = (
    "Зеркало работает только на просмотр: изменения вносите на рабочем сайте "
    "autoserviceaisolution.ru"
)


class MirrorReadOnlyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.method not in READ_METHODS and request.url.path not in ALLOWED_WRITES:
            return JSONResponse(status_code=423, content={"detail": MESSAGE})
        return await call_next(request)


def read_status(path: str) -> dict:
    """What the refresher wrote after the last refresh (time, duration); {} if nothing yet."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
