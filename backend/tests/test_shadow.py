import httpx

from app.core import shadow


def test_only_yandex_reads_are_allowed() -> None:
    assert shadow.is_allowed("GET", "cloud-api.yandex.net")
    assert shadow.is_allowed("get", "downloader.disk.yandex.ru")
    assert shadow.is_allowed("HEAD", "yandex.ru")
    assert not shadow.is_allowed("PUT", "cloud-api.yandex.net")
    assert not shadow.is_allowed("POST", "cloud-api.yandex.net")
    assert not shadow.is_allowed("DELETE", "cloud-api.yandex.net")
    assert not shadow.is_allowed("GET", "api.5systems.ru")
    assert not shadow.is_allowed("GET", "evil-yandex.net.example.com")
    assert not shadow.is_allowed("GET", None)


def test_the_guard_answers_503_locally_and_lets_yandex_reads_through(monkeypatch) -> None:
    monkeypatch.setattr(httpx.Client, "send", httpx.Client.send)  # restored after the test
    monkeypatch.setattr(httpx.AsyncClient, "send", httpx.AsyncClient.send)
    monkeypatch.setattr(shadow, "_installed", False)
    shadow.install_outbound_guard()
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.host}")
        return httpx.Response(200, text="real")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert client.get("https://cloud-api.yandex.net/v1/disk/resources").status_code == 200
        blocked_put = client.put("https://cloud-api.yandex.net/v1/disk/resources", content=b"x")
        blocked_zeon = client.get("https://zeon.example.com/api")
        blocked_post = client.post("https://api.5systems.ru/x", json={})
    assert calls == ["GET cloud-api.yandex.net"]  # the other three never reached the transport
    assert (blocked_put.status_code, blocked_zeon.status_code, blocked_post.status_code) == (
        503,
        503,
        503,
    )
