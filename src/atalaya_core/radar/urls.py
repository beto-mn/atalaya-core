from urllib.parse import SplitResult, urlsplit, urlunsplit

DEFAULT_PORTS = {"http": 80, "https": 443}


def normalize_url(url: str) -> str:
    """Canonical form of a URL, the key that makes an item unique.

    Lowercases the scheme and host, drops the default port, the fragment, the `utm_*`
    parameters and a trailing `/` of the path. Raises `ValueError` when the URL has no
    scheme or host, or an invalid port.
    """
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = parts.hostname
    if not scheme or not host:
        raise ValueError("url has no scheme or host")
    if ":" in host:
        host = f"[{host}]"
    port = parts.port
    netloc = host if port is None or port == DEFAULT_PORTS.get(scheme) else f"{host}:{port}"
    userinfo, has_userinfo, _ = parts.netloc.rpartition("@")
    if has_userinfo:
        netloc = f"{userinfo}@{netloc}"
    query = "&".join(
        pair
        for pair in parts.query.split("&")
        if pair and not pair.split("=", 1)[0].lower().startswith("utm_")
    )
    return urlunsplit(SplitResult(scheme, netloc, parts.path.rstrip("/"), query, ""))


def is_http_url(url: str) -> bool:
    """True for an absolute http or https URL with a host and no credentials."""
    try:
        parts = urlsplit(url)
        _ = parts.port  # raises ValueError for an invalid port
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname) and "@" not in parts.netloc
