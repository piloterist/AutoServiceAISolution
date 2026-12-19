"""Shadow mode (see Settings.shadow_mode): a full backend on the local server that must not act
on the outside world while the cloud backend is still the main one.

Writes to its own database are allowed (it is a rehearsal of the real thing), but:
- no background jobs run (see app.main.lifespan);
- every outgoing HTTP request is answered locally with 503 instead of being sent, EXCEPT reads
  (GET/HEAD) from Yandex hosts (files of the Disk are only read). So nothing is written to
  Yandex.Disk and Zeon, SpeechKit, YandexGPT and 5Systems are never called; callers see an
  ordinary failed request.
"""

import httpx

ALLOWED_READ_HOST_SUFFIXES = (".yandex.net", ".yandex.ru", ".yandex.com")
READ_METHODS = {"GET", "HEAD"}

_installed = False


def is_allowed(method: str, host: str | None) -> bool:
    host = (host or "").lower()
    return method.upper() in READ_METHODS and any(
        host == suffix.lstrip(".") or host.endswith(suffix) for suffix in ALLOWED_READ_HOST_SUFFIXES
    )


def _blocked(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        503,
        request=request,
        text="shadow mode: outgoing requests are blocked (read-only to Yandex)",
    )


def install_outbound_guard() -> None:
    """Idempotent: wraps httpx's sync and async clients once per process."""
    global _installed
    if _installed:
        return
    original_send = httpx.Client.send
    original_async_send = httpx.AsyncClient.send

    def send(self, request, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        if is_allowed(request.method, request.url.host):
            return original_send(self, request, *args, **kwargs)
        return _blocked(request)

    async def async_send(self, request, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        if is_allowed(request.method, request.url.host):
            return await original_async_send(self, request, *args, **kwargs)
        return _blocked(request)

    httpx.Client.send = send
    httpx.AsyncClient.send = async_send
    _installed = True
