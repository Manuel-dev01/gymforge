import httpx
import pytest

from gymforge.neurons import fetch as f


def serve(status=200, body=b"tar", headers=None):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(status, stream=httpx.ByteStream(body), headers=headers)

    return httpx.MockTransport(handler), seen


@pytest.mark.parametrize(
    "url",
    ["http://example.org/a", "file:///etc/passwd", "https://user:pw@example.org/", "https://", "https://[bad/",
     "https://example.org/\x01", "https://example.org/a\nb", "https://ex\u00e4mple.org/", "https://example.org/\ud800"],
)
def test_bad_urls(url):
    with pytest.raises(f.FetchError):
        f.fetch_package(url)


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "169.254.169.254", "10.0.0.1", "[::1]", "192.168.1.1", "[::ffff:127.0.0.1]", "0.0.0.0"]
)
def test_private_addresses_are_refused(host):
    with pytest.raises(f.FetchError, match="non_public_address"):
        f.fetch_package(f"https://{host}/x")


def test_connects_to_vetted_ip(monkeypatch):
    monkeypatch.setattr(f, "_public_ip", lambda host, port: "93.184.216.34")
    transport, seen = serve()
    assert f.fetch_package("https://example.org/p.tar?x=1", transport=transport) == b"tar"
    assert seen[0].url.host == "93.184.216.34" and seen[0].headers["host"] == "example.org"
    assert seen[0].extensions["sni_hostname"] == "example.org"


def test_whatever_goes_wrong_is_a_failed_download(monkeypatch):
    def explode(request):
        raise RuntimeError("nobody foresaw this")

    monkeypatch.setattr(f, "_public_ip", lambda host, port: "93.184.216.34")
    with pytest.raises(f.FetchError, match="transport:RuntimeError"):
        f.fetch_package("https://example.org/x", transport=httpx.MockTransport(explode))


def test_limits_and_redirects():
    big, _ = serve(body=b"x" * (f.MAX_TAR_BYTES + 1))
    with pytest.raises(f.FetchError, match="too_large"):
        f.fetch_package("http://localhost/x", allow_local=True, transport=big)
    redirect, _ = serve(302, headers={"location": "http://169.254.169.254/"})
    with pytest.raises(f.FetchError, match="http_302"):
        f.fetch_package("http://localhost/x", allow_local=True, transport=redirect)
