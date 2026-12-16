import logging
from collections.abc import Sequence
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address
from typing import Final

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)

NETWORK_NOT_ALLOWED: Final = "network_not_allowed"
HOST_NOT_ALLOWED: Final = "host_not_allowed"
ORIGIN_NOT_ALLOWED: Final = "origin_not_allowed"

# Methods that cannot change state. Any other method, including unknown ones, needs an `Origin`.
_SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})
_WEBSOCKET_POLICY_VIOLATION: Final = 1008

type IPAddress = IPv4Address | IPv6Address
type IPNetwork = IPv4Network | IPv6Network


def _header_values(scope: Scope, name: bytes) -> list[str]:
    return [value.decode("latin-1") for key, value in scope["headers"] if key == name]


def _parse_ip(raw: str) -> IPAddress | None:
    try:
        ip = ip_address(raw.strip())
    except ValueError:
        return None
    if isinstance(ip, IPv6Address) and ip.ipv4_mapped is not None:
        # A dual-stack listener reports an IPv4 peer as `::ffff:a.b.c.d`.
        return ip.ipv4_mapped
    return ip


def _in_networks(ip: IPAddress, networks: Sequence[IPNetwork]) -> bool:
    return any(ip in network for network in networks)


class RequestChecksMiddleware:
    """Reject requests from a disallowed network, `Host` or `Origin` (BR-SEC-001 to 005).

    Pure ASGI and registered as the outermost middleware, so every response, including
    404s and `OPTIONS`, passes the checks. Any check that cannot be evaluated rejects.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        allowed_networks: Sequence[IPNetwork],
        allowed_hosts: Sequence[str],
        allowed_origins: Sequence[str],
        trusted_proxies: Sequence[IPNetwork],
    ) -> None:
        self.app = app
        self.allowed_networks = tuple(allowed_networks)
        self.allowed_hosts = frozenset(host.lower() for host in allowed_hosts)
        self.allowed_origins = frozenset(origin.lower() for origin in allowed_origins)
        self.trusted_proxies = tuple(trusted_proxies)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            logger.warning("request_rejected scope_type=%s", scope["type"])
            await send({"type": "websocket.close", "code": _WEBSOCKET_POLICY_VIOLATION})
            return

        error_code = self._first_failure(scope)
        if error_code is None:
            await self.app(scope, receive, send)
            return
        # BR-SEC-006: log only the code and the method, never the IP, host or path.
        logger.warning("request_rejected error_code=%s method=%s", error_code, scope["method"])
        await JSONResponse({"error_code": error_code}, status_code=403)(scope, receive, send)

    def _first_failure(self, scope: Scope) -> str | None:
        if not self._network_allowed(scope):
            return NETWORK_NOT_ALLOWED
        if not self._host_allowed(scope):
            return HOST_NOT_ALLOWED
        if scope["method"] not in _SAFE_METHODS and not self._origin_allowed(scope):
            return ORIGIN_NOT_ALLOWED
        return None

    def _source_ip(self, scope: Scope) -> IPAddress | None:
        client = scope.get("client")
        if client is None:
            return None
        peer = _parse_ip(client[0])
        if peer is None or not _in_networks(peer, self.trusted_proxies):
            return peer
        # Only a trusted proxy may say who the real client is, and it must say it once.
        forwarded = _header_values(scope, b"x-forwarded-for")
        return _parse_ip(forwarded[0]) if len(forwarded) == 1 else None

    def _network_allowed(self, scope: Scope) -> bool:
        ip = self._source_ip(scope)
        return ip is not None and _in_networks(ip, self.allowed_networks)

    def _host_allowed(self, scope: Scope) -> bool:
        hosts = _header_values(scope, b"host")
        return len(hosts) == 1 and hosts[0].lower() in self.allowed_hosts

    def _origin_allowed(self, scope: Scope) -> bool:
        origins = _header_values(scope, b"origin")
        return len(origins) == 1 and origins[0].lower() in self.allowed_origins
