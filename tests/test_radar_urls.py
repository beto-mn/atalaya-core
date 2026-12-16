import pytest

from atalaya_core.radar.urls import is_http_url, normalize_url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("HTTPS://Blog.Example.COM/Posts/One", "https://blog.example.com/Posts/One"),
        ("https://example.com:443/a", "https://example.com/a"),
        ("http://example.com:80/a", "http://example.com/a"),
        ("https://example.com:8443/a", "https://example.com:8443/a"),
        ("https://example.com/a#section", "https://example.com/a"),
        ("https://example.com/a?utm_source=x&id=7&UTM_medium=y", "https://example.com/a?id=7"),
        ("https://example.com/a?utm_source=x", "https://example.com/a"),
        ("https://example.com/a/", "https://example.com/a"),
        ("https://example.com/", "https://example.com"),
        ("  https://example.com/a  ", "https://example.com/a"),
        ("https://example.com/post/42/?utm_source=feed#top", "https://example.com/post/42"),
        ("https://[::1]:443/a", "https://[::1]/a"),
        ("https://example.com/a?q=one+two&geo=US", "https://example.com/a?q=one+two&geo=US"),
    ],
)
def test_normalize_url_follows_the_rule_for_a_unique_url(url: str, expected: str) -> None:
    assert normalize_url(url) == expected


def test_two_spellings_of_the_same_page_have_one_normalized_url() -> None:
    first = normalize_url("https://www.example.com/post/42/")
    second = normalize_url("HTTPS://www.example.com:443/post/42?utm_source=feed")

    assert first == second


@pytest.mark.parametrize(
    "url", ["", "/relative/path", "example.com/a", "https://", "https://x:abc/"]
)
def test_normalize_url_rejects_what_is_not_an_absolute_url(url: str) -> None:
    with pytest.raises(ValueError, match=r"url|Port"):
        normalize_url(url)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://example.com/a", True),
        ("http://example.com", True),
        ("javascript:alert(1)", False),
        ("ftp://example.com/a", False),
        ("https://user:pass@example.com/a", False),
        ("https://:p@example.com/", False),
        ("https://:@example.com/", False),
        ("https://@example.com/", False),
        ("https://example.com/@user", True),
        ("https://example.com/?q=a@b", True),
        ("https:///no-host", False),
        ("https://example.com:abc/", False),
        ("/relative", False),
    ],
)
def test_is_http_url_only_accepts_absolute_http_urls_without_credentials(
    url: str, expected: bool
) -> None:
    assert is_http_url(url) is expected
