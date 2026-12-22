import asyncio
import json
import logging
import re
from typing import Any

import pytest
from conftest import ClientFactory
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from starlette.routing import Route
from starlette.types import Message, Receive, Scope, Send

from atalaya_core.config import Settings
from atalaya_core.db import SessionDep
from atalaya_core.main import create_app
from atalaya_core.security import RequestChecksMiddleware

ALLOWED_ORIGIN = {"Origin": "http://localhost:9000"}
WRITE_METHODS = ["POST", "PUT", "PATCH", "DELETE"]
PROXY_IP = "172.18.0.5"


def _error_body(error_code: str) -> dict[str, str]:
    return {"error_code": error_code}


def _app(**overrides: Any) -> FastAPI:
    app = create_app(Settings(**overrides))

    def echo() -> dict[str, bool]:
        return {"reached": True}

    for method in WRITE_METHODS:
        app.add_api_route(
            "/api/test/echo", echo, methods=[method], operation_id=f"echo_{method.lower()}"
        )
    return app


# BR-SEC-001: allowed network


def test_request_from_loopback_passes(client: TestClient) -> None:
    assert client.get("/api/health").status_code == 200


@pytest.mark.parametrize("source", ["127.8.9.10", "::1"])
def test_every_address_of_an_allowed_network_passes(
    make_client: ClientFactory, source: str
) -> None:
    client = make_client(create_app(Settings()), source=source)

    assert client.get("/api/health").status_code == 200


@pytest.mark.parametrize("source", ["192.168.1.20", "10.0.0.1", "::2"])
def test_request_from_another_network_is_rejected(make_client: ClientFactory, source: str) -> None:
    client = make_client(create_app(Settings()), source=source)

    response = client.get("/api/health")

    assert response.status_code == 403
    assert response.json() == _error_body("network_not_allowed")


def test_ipv4_mapped_ipv6_peer_is_checked_as_ipv4(make_client: ClientFactory) -> None:
    allowed = make_client(create_app(Settings()), source="::ffff:127.0.0.1")
    rejected = make_client(create_app(Settings()), source="::ffff:192.168.1.20")

    assert allowed.get("/api/health").status_code == 200
    assert rejected.get("/api/health").status_code == 403


@pytest.mark.parametrize(
    "source", ["127.0.0.1", "192.168.1.20", "::ffff:127.0.0.1", "::ffff:192.168.1.20"]
)
def test_ipv4_mapped_network_in_allowed_networks_never_grants_access(
    make_client: ClientFactory, source: str
) -> None:
    # An IPv4 peer is evaluated as IPv4 (including `::ffff:a.b.c.d`), so `::ffff:0:0/96`
    # never matches it.
    client = make_client(create_app(Settings(allowed_networks=["::ffff:0:0/96"])), source=source)

    response = client.get("/api/health")

    assert response.status_code == 403
    assert response.json() == _error_body("network_not_allowed")


def test_allowed_networks_are_configurable(make_client: ClientFactory) -> None:
    app = create_app(Settings(allowed_networks=["192.168.1.0/24"]))
    inside = make_client(app, source="192.168.1.20")
    outside = make_client(app, source="127.0.0.1")

    assert inside.get("/api/health").status_code == 200
    assert outside.get("/api/health").json() == _error_body("network_not_allowed")


def test_empty_allowed_networks_reject_everything(make_client: ClientFactory) -> None:
    client = make_client(create_app(Settings(allowed_networks=[])))

    assert client.get("/api/health").json() == _error_body("network_not_allowed")


def test_unreadable_client_address_is_rejected(make_client: ClientFactory) -> None:
    # Starlette's default test client reports the peer as "testclient", not an IP.
    client = make_client(create_app(Settings()), source="testclient")

    response = client.get("/api/health")

    assert response.status_code == 403
    assert response.json() == _error_body("network_not_allowed")


def test_unreadable_client_address_is_rejected_when_a_proxy_is_trusted(
    make_client: ClientFactory,
) -> None:
    client = make_client(create_app(Settings(trusted_proxies=[PROXY_IP])), source="testclient")

    response = client.get("/api/health")

    assert response.status_code == 403
    assert response.json() == _error_body("network_not_allowed")


# BR-SEC-001: the proxy header is trusted only from a trusted proxy


def _proxied_client(make_client: ClientFactory, peer: str, forwarded: str | None) -> TestClient:
    app = create_app(Settings(trusted_proxies=[PROXY_IP]))
    headers = {} if forwarded is None else {"X-Forwarded-For": forwarded}
    return make_client(app, source=peer, headers=headers)


def test_forwarded_address_is_used_when_the_peer_is_a_trusted_proxy(
    make_client: ClientFactory,
) -> None:
    assert _proxied_client(make_client, PROXY_IP, "127.0.0.1").get("/api/health").status_code == 200
    rejected = _proxied_client(make_client, PROXY_IP, "192.168.1.20").get("/api/health")
    assert rejected.json() == _error_body("network_not_allowed")


def test_forwarded_address_is_ignored_when_the_peer_is_not_a_trusted_proxy(
    make_client: ClientFactory,
) -> None:
    response = _proxied_client(make_client, "192.168.1.20", "127.0.0.1").get("/api/health")

    assert response.status_code == 403
    assert response.json() == _error_body("network_not_allowed")


def test_forwarded_address_is_ignored_when_no_proxy_is_configured(
    make_client: ClientFactory,
) -> None:
    client = make_client(
        create_app(Settings()), source="192.168.1.20", headers={"X-Forwarded-For": "127.0.0.1"}
    )

    assert client.get("/api/health").status_code == 403


@pytest.mark.parametrize("forwarded", [None, "", "not-an-ip", "127.0.0.1, 127.0.0.1", "127.0.0.1,"])
def test_missing_or_malformed_forwarded_address_from_a_trusted_proxy_is_rejected(
    make_client: ClientFactory, forwarded: str | None
) -> None:
    response = _proxied_client(make_client, PROXY_IP, forwarded).get("/api/health")

    assert response.status_code == 403
    assert response.json() == _error_body("network_not_allowed")


# BR-SEC-002: allowed Host


@pytest.mark.parametrize("host", ["localhost:9000", "127.0.0.1:9000", "LOCALHOST:9000"])
def test_allowed_host_passes(client: TestClient, host: str) -> None:
    assert client.get("/api/health", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize(
    "host", ["evil.example", "evil.example:9000", "localhost", "localhost:9001", ""]
)
def test_host_outside_the_list_is_rejected(client: TestClient, host: str) -> None:
    response = client.get("/api/health", headers={"Host": host})

    assert response.status_code == 403
    assert response.json() == _error_body("host_not_allowed")


def test_hosts_are_configurable(make_client: ClientFactory) -> None:
    client = make_client(create_app(Settings(allowed_hosts=["atalaya.example:9000"])))

    assert client.get("/api/health").json() == _error_body("host_not_allowed")
    assert client.get("/api/health", headers={"Host": "atalaya.example:9000"}).status_code == 200


def test_empty_allowed_hosts_reject_everything(make_client: ClientFactory) -> None:
    client = make_client(create_app(Settings(allowed_hosts=[])))

    assert client.get("/api/health").json() == _error_body("host_not_allowed")


# BR-SEC-003: allowed Origin on writes


@pytest.mark.parametrize("method", WRITE_METHODS)
@pytest.mark.parametrize("origin", ["http://localhost:9000", "http://127.0.0.1:9000"])
def test_write_with_an_allowed_origin_passes(
    make_client: ClientFactory, method: str, origin: str
) -> None:
    client = make_client(_app())

    response = client.request(method, "/api/test/echo", headers={"Origin": origin})

    assert response.status_code == 200
    assert response.json() == {"reached": True}


@pytest.mark.parametrize("method", WRITE_METHODS)
def test_write_without_origin_is_rejected(make_client: ClientFactory, method: str) -> None:
    client = make_client(_app())

    response = client.request(method, "/api/test/echo")

    assert response.status_code == 403
    assert response.json() == _error_body("origin_not_allowed")


@pytest.mark.parametrize(
    "origin", ["http://evil.example", "http://localhost:9001", "https://localhost:9000", "null", ""]
)
def test_write_with_a_disallowed_origin_is_rejected(
    make_client: ClientFactory, origin: str
) -> None:
    client = make_client(_app())

    response = client.post("/api/test/echo", headers={"Origin": origin})

    assert response.status_code == 403
    assert response.json() == _error_body("origin_not_allowed")


def test_write_reaches_the_route_with_an_allowed_origin(make_client: ClientFactory) -> None:
    client = make_client(_app())

    response = client.post("/api/test/echo", headers=ALLOWED_ORIGIN)

    assert response.json() == {"reached": True}


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
def test_read_methods_do_not_need_an_origin(client: TestClient, method: str) -> None:
    assert client.request(method, "/api/health").status_code != 403


def test_read_with_a_foreign_origin_is_not_rejected(client: TestClient) -> None:
    response = client.get("/api/health", headers={"Origin": "http://evil.example"})

    assert response.status_code == 200


def test_an_unknown_method_is_treated_as_a_write(make_client: ClientFactory) -> None:
    client = make_client(_app())

    response = client.request("PURGE", "/api/health")

    assert response.status_code == 403
    assert response.json() == _error_body("origin_not_allowed")


def test_origins_are_configurable(make_client: ClientFactory) -> None:
    client = make_client(_app(allowed_origins=["http://atalaya.example:9000"]))

    assert client.post("/api/test/echo", headers=ALLOWED_ORIGIN).status_code == 403
    response = client.post("/api/test/echo", headers={"Origin": "http://atalaya.example:9000"})
    assert response.status_code == 200


def test_empty_allowed_origins_reject_every_write(make_client: ClientFactory) -> None:
    client = make_client(_app(allowed_origins=[]))

    assert client.post("/api/test/echo", headers=ALLOWED_ORIGIN).status_code == 403
    assert client.get("/api/health").status_code == 200


# BR-SEC-005: fail closed on malformed input, driven through the raw ASGI interface


async def _call_async(
    scope_overrides: dict[str, Any],
    *,
    settings: Settings | None = None,
) -> tuple[list[Message], bool]:
    settings = settings or Settings()
    reached = False

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        nonlocal reached
        reached = True

    middleware = RequestChecksMiddleware(
        inner,
        allowed_networks=settings.allowed_networks,
        allowed_hosts=settings.allowed_hosts,
        allowed_origins=settings.allowed_origins,
        trusted_proxies=settings.trusted_proxies,
    )
    scope: Scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/health",
        "client": ("127.0.0.1", 50000),
        "headers": [(b"host", b"localhost:9000")],
    } | scope_overrides
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    await middleware(scope, receive, send)
    return sent, reached


def _call(
    scope_overrides: dict[str, Any], *, settings: Settings | None = None
) -> tuple[list[Message], bool]:
    return asyncio.run(_call_async(scope_overrides, settings=settings))


def _body(sent: list[Message]) -> dict[str, str]:
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    parsed: dict[str, str] = json.loads(body)
    return parsed


def test_baseline_request_reaches_the_app() -> None:
    sent, reached = _call({})

    assert reached
    assert sent == []


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ([], "host_not_allowed"),
        ([(b"host", b"localhost:9000"), (b"host", b"localhost:9000")], "host_not_allowed"),
        ([(b"host", b"localhost:9000"), (b"host", b"evil.example")], "host_not_allowed"),
    ],
)
def test_missing_or_repeated_host_is_rejected(
    headers: list[tuple[bytes, bytes]], expected: str
) -> None:
    sent, reached = _call({"headers": headers})

    assert not reached
    assert sent[0]["status"] == 403
    assert _body(sent) == _error_body(expected)


@pytest.mark.parametrize("method", ["get", "head", "options", "Get", "post"])
def test_method_in_another_case_is_not_a_safe_method(method: str) -> None:
    # HTTP methods are case-sensitive: only the exact `GET`, `HEAD` and `OPTIONS` skip the Origin.
    sent, reached = _call({"method": method})

    assert not reached
    assert sent[0]["status"] == 403
    assert _body(sent) == _error_body("origin_not_allowed")


def test_repeated_origin_is_rejected() -> None:
    headers = [
        (b"host", b"localhost:9000"),
        (b"origin", b"http://localhost:9000"),
        (b"origin", b"http://localhost:9000"),
    ]

    sent, reached = _call({"method": "POST", "headers": headers})

    assert not reached
    assert _body(sent) == _error_body("origin_not_allowed")


def test_missing_client_address_is_rejected() -> None:
    sent, reached = _call({"client": None})

    assert not reached
    assert _body(sent) == _error_body("network_not_allowed")


def test_repeated_forwarded_header_from_a_trusted_proxy_is_rejected() -> None:
    headers = [
        (b"host", b"localhost:9000"),
        (b"x-forwarded-for", b"127.0.0.1"),
        (b"x-forwarded-for", b"127.0.0.1"),
    ]

    sent, reached = _call(
        {"client": (PROXY_IP, 1), "headers": headers},
        settings=Settings(trusted_proxies=[PROXY_IP]),
    )

    assert not reached
    assert _body(sent) == _error_body("network_not_allowed")


def test_websocket_connections_are_closed() -> None:
    sent, reached = _call({"type": "websocket"})

    assert not reached
    assert sent == [{"type": "websocket.close", "code": 1008}]


def test_lifespan_passes_through() -> None:
    sent, reached = _call({"type": "lifespan"})

    assert reached
    assert sent == []


def test_rejection_body_has_only_the_error_code(client: TestClient) -> None:
    response = client.get("/api/health", headers={"Host": "evil.example"})

    assert response.headers["content-type"] == "application/json"
    assert response.json() == _error_body("host_not_allowed")


def test_rejection_logs_the_code_and_method_but_not_the_address_or_host(
    caplog: pytest.LogCaptureFixture, make_client: ClientFactory
) -> None:
    client = make_client(
        create_app(Settings()), source="10.9.8.7", base_url="http://evil.example:9000"
    )

    with caplog.at_level(logging.DEBUG):
        client.get("/api/health")

    lines = [r.getMessage() for r in caplog.records if r.name == "atalaya_core.security"]
    assert lines == ["request_rejected error_code=network_not_allowed method=GET"]
    assert "10.9.8.7" not in lines[0]
    assert "evil.example" not in lines[0]


# AC5: the checks cover every registered route, including 404 and OPTIONS


def _concrete_path(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


def _app_with_extra_routes() -> FastAPI:
    app = _app()

    @app.put("/api/test/items/{item_id}")
    def put_item(item_id: int) -> dict[str, int]:
        return {"item_id": item_id}

    @app.delete("/api/test/items/{item_id}")
    def delete_item(item_id: int) -> None:
        return None

    @app.post("/api/test/session")
    def write_with_session(session: SessionDep) -> dict[str, bool]:
        # A route like the ones the modules will add: it depends on the database session.
        return {"reached": session.in_transaction()}

    return app


def _route_cases(app: FastAPI) -> list[tuple[str, str]]:
    # FastAPI nests included routers inside `app.routes`, so the OpenAPI schema is the public
    # list of API routes. Plain Starlette routes (the schema itself) come from `app.routes`.
    api_cases = [
        (method.upper(), _concrete_path(path))
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    ]
    plain_cases = [
        (method, route.path)
        for route in app.routes
        if isinstance(route, Route)
        for method in sorted(route.methods or [])
    ]
    # A path no route serves and the preflight method are covered too.
    return [*api_cases, *plain_cases, ("GET", "/api/does-not-exist"), ("OPTIONS", "/api/health")]


def test_the_route_walk_sees_the_real_routes() -> None:
    cases = _route_cases(_app_with_extra_routes())

    assert ("GET", "/api/health") in cases
    assert ("GET", "/api/openapi.json") in cases
    assert ("POST", "/api/test/echo") in cases
    assert ("PUT", "/api/test/items/1") in cases
    assert ("DELETE", "/api/test/items/1") in cases
    assert ("POST", "/api/test/session") in cases


def _assert_rejected(response: Response, method: str, path: str, error_code: str) -> None:
    assert response.status_code == 403, (method, path)
    if method != "HEAD":  # a HEAD response has no body
        assert response.json() == _error_body(error_code), (method, path)


def test_every_route_and_method_is_checked(make_client: ClientFactory) -> None:
    app = _app_with_extra_routes()
    cases = _route_cases(app)
    good = make_client(app)
    foreign_network = make_client(app, source="10.0.0.1")

    for method, path in cases:
        wrote = method not in {"GET", "HEAD", "OPTIONS"}
        origin = ALLOWED_ORIGIN if wrote else {}

        by_network = foreign_network.request(method, path, headers=origin)
        by_host = good.request(method, path, headers={**origin, "Host": "evil.example"})

        _assert_rejected(by_network, method, path, "network_not_allowed")
        _assert_rejected(by_host, method, path, "host_not_allowed")
        if wrote:
            _assert_rejected(good.request(method, path), method, path, "origin_not_allowed")
