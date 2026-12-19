"""Local mirror mode (see Settings.mirror_mode): the site is a read-only copy.

Only the login (it just checks the password) may use a non-reading HTTP method; everything else that
would change data answers 423. Reads are untouched.
"""

import json
import re
from pathlib import Path

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

READ_METHODS = {"GET", "HEAD", "OPTIONS"}
ALLOWED_WRITES = {"/api/v1/auth/login"}
# The camera node also feeds the mirror directly (live video, the fresh frame of a bay): that data
# is held in memory or replaced by the next refresh, so it may be written even in a read-only copy.
ALLOWED_WRITE_PATTERNS = (
    re.compile(r"^/api/v1/bays/live/segments/[^/]+$"),
    re.compile(r"^/api/v1/bays/[0-9a-fA-F-]{36}/live/watch$"),
    re.compile(r"^/api/v1/bays/[0-9a-fA-F-]{36}/latest-frame$"),
    re.compile(r"^/api/v1/bays/heartbeat$"),  # «узел на связи»
)
MESSAGE = (
    "Зеркало работает только на просмотр: изменения вносите на рабочем сайте "
    "autoserviceaisolution.ru"
)


class MirrorReadOnlyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        path = request.url.path
        if (
            request.method not in READ_METHODS
            and path not in ALLOWED_WRITES
            and not any(pattern.match(path) for pattern in ALLOWED_WRITE_PATTERNS)
        ):
            return JSONResponse(status_code=423, content={"detail": MESSAGE})
        return await call_next(request)


def read_status(path: str) -> dict:
    """What the refresher wrote after the last refresh (time, duration); {} if nothing yet."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
