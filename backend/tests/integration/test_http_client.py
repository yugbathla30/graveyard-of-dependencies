from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest
import respx

from app.services.providers.base import BadCredentials, NotFound, ProviderError, RateLimited, ResponseTooLarge
from app.services.providers.http import ALLOWED_HOSTS, HttpClient


class Sleeper:
    def __init__(self):
        self.calls = []

    async def __call__(self, s):
        self.calls.append(s)


@pytest.fixture
def sleeper():
    return Sleeper()


@pytest.fixture
async def client(sleeper):
    c = HttpClient(sleep=sleeper)
    yield c
    await c.aclose()


URL = "https://registry.npmjs.org/x"


@respx.mock
async def test_get_json_ok_and_user_agent(client):
    route = respx.get(URL).respond(200, json={"a": 1})
    assert await client.get_json(URL) == {"a": 1}
    assert route.calls[0].request.headers["user-agent"] == "graveyard-of-dependencies/1.0"


@respx.mock
async def test_params_and_headers_forwarded(client):
    route = respx.get("https://api.github.com/x").respond(200, json=[])
    await client.get_json("https://api.github.com/x", headers={"X-T": "1"}, params={"per_page": 5})
    req = route.calls[0].request
    assert req.headers["x-t"] == "1" and req.url.params["per_page"] == "5"


@respx.mock
async def test_post_json(client):
    route = respx.post("https://api.osv.dev/v1/querybatch").respond(200, json={"results": []})
    assert await client.post_json("https://api.osv.dev/v1/querybatch", {"q": 1}) == {"results": []}
    assert route.calls[0].request.content == b'{"q":1}' or b'"q"' in route.calls[0].request.content


@respx.mock
async def test_get_text(client):
    respx.get("https://raw.githubusercontent.com/o/r/main/a").respond(200, text="hello")
    assert await client.get_text("https://raw.githubusercontent.com/o/r/main/a", max_bytes=100) == "hello"


@respx.mock
async def test_retries_503_with_exponential_backoff(client, sleeper):
    route = respx.get(URL).mock(side_effect=[httpx.Response(503), httpx.Response(502), httpx.Response(200, json={"ok": 1})])
    assert await client.get_json(URL) == {"ok": 1}
    assert route.call_count == 3
    assert sleeper.calls == [0.5, 1.0]


@respx.mock
async def test_gives_up_after_three_attempts(client, sleeper):
    route = respx.get(URL).respond(500)
    with pytest.raises(ProviderError):
        await client.get_json(URL)
    assert route.call_count == 3
    assert len(sleeper.calls) == 2


@respx.mock
async def test_retries_timeouts_and_connect_errors(client, sleeper):
    route = respx.get(URL).mock(side_effect=[httpx.ConnectTimeout("t"), httpx.ConnectError("c"),
                                             httpx.Response(200, json=[1])])
    assert await client.get_json(URL) == [1]
    assert route.call_count == 3


@respx.mock
async def test_timeout_exhausted_raises_provider_error(client):
    respx.get(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(ProviderError):
        await client.get_json(URL)


@respx.mock
async def test_retry_after_honoured_and_capped(client, sleeper):
    respx.get(URL).mock(side_effect=[httpx.Response(429, headers={"Retry-After": "7"}),
                                     httpx.Response(503, headers={"Retry-After": "999"}),
                                     httpx.Response(200, json={})])
    await client.get_json(URL)
    assert sleeper.calls == [7.0, 30.0]


@respx.mock
async def test_github_asking_for_a_pause_is_not_a_refusal(client, sleeper):
    respx.get(URL).mock(side_effect=[httpx.Response(403, headers={"Retry-After": "60"}), httpx.Response(200, json=[1])])
    assert await client.get_json(URL) == [1] and sleeper.calls == [60.0]


@respx.mock
async def test_a_long_pause_is_not_waited_for(client, sleeper):
    route = respx.get(URL).respond(403, headers={"Retry-After": "900"})
    with pytest.raises(RateLimited):
        await client.get_json(URL)
    assert route.call_count == 1 and sleeper.calls == []


@respx.mock
async def test_429_exhausted_is_rate_limited(client):
    respx.get(URL).respond(429, headers={"Retry-After": "1"})
    with pytest.raises(RateLimited):
        await client.get_json(URL)


@respx.mock
async def test_404_not_found_no_retry(client, sleeper):
    route = respx.get(URL).respond(404)
    with pytest.raises(NotFound):
        await client.get_json(URL)
    assert route.call_count == 1 and sleeper.calls == []


@respx.mock
@pytest.mark.parametrize("status", [400, 401, 403, 410, 422])
async def test_other_4xx_is_provider_error_without_retry(client, status):
    route = respx.get(URL).respond(status)
    with pytest.raises(ProviderError) as ei:
        await client.get_json(URL)
    assert not isinstance(ei.value, (NotFound, RateLimited))
    assert isinstance(ei.value, BadCredentials) is (status == 401)
    assert route.call_count == 1


@respx.mock
@pytest.mark.parametrize("status", [403, 429])
async def test_github_rate_limit_headers(client, sleeper, status):
    url = "https://api.github.com/repos/o/r"
    route = respx.get(url).respond(status, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1750000000"})
    with pytest.raises(RateLimited) as ei:
        await client.get_json(url)
    assert route.call_count == 1 and sleeper.calls == []
    assert ei.value.reset_at == datetime.fromtimestamp(1750000000, tz=timezone.utc)


@respx.mock
async def test_403_with_remaining_quota_is_plain_error(client):
    url = "https://api.github.com/repos/o/r"
    respx.get(url).respond(403, headers={"x-ratelimit-remaining": "42"})
    with pytest.raises(ProviderError) as ei:
        await client.get_json(url)
    assert not isinstance(ei.value, RateLimited)


@respx.mock
async def test_redirects_not_followed(client):
    respx.get(URL).respond(302, headers={"Location": "https://evil.example.com/"})
    with pytest.raises(ProviderError):
        await client.get_json(URL)


@respx.mock
async def test_invalid_json_body(client):
    respx.get(URL).respond(200, text="<html>")
    with pytest.raises(ProviderError):
        await client.get_json(URL)


@respx.mock
async def test_size_cap_by_content_length(client):
    respx.get(URL).respond(200, content=b"x" * 5000)
    with pytest.raises(ResponseTooLarge):
        await client.get_json(URL, max_bytes=1000)


@respx.mock
async def test_size_cap_enforced_while_streaming_without_content_length(client):
    read = {"n": 0}

    async def gen():
        for _ in range(100):
            read["n"] += 1
            yield b"x" * 1000

    respx.get(URL).mock(return_value=httpx.Response(200, content=gen()))
    with pytest.raises(ResponseTooLarge):
        await client.get_json(URL, max_bytes=3500)
    assert read["n"] < 100  # stopped early, never buffered the whole body


@respx.mock
async def test_size_cap_get_text(client):
    respx.get("https://raw.githubusercontent.com/o/r/main/a").respond(200, text="y" * 200)
    with pytest.raises(ResponseTooLarge):
        await client.get_text("https://raw.githubusercontent.com/o/r/main/a", max_bytes=100)


@pytest.mark.parametrize("url", [
    "https://evil.example.com/x",
    "https://registry.npmjs.org.evil.com/x",
    "http://registry.npmjs.org/x",
    "https://169.254.169.254/latest/meta-data",
    "https://user:pw@registry.npmjs.org/x",
    "https://registry.npmjs.org:8443/x",
    "file:///etc/passwd",
    "not a url",
])
async def test_host_allowlist_blocks_before_any_request(client, url):
    with respx.mock(assert_all_called=False) as router:
        with pytest.raises(ProviderError):
            await client.get_json(url)
        with pytest.raises(ProviderError):
            await client.post_json(url, {})
        assert router.calls.call_count == 0


def test_allowed_hosts_exact():
    assert ALLOWED_HOSTS == {"registry.npmjs.org", "pypi.org", "api.github.com", "raw.githubusercontent.com", "api.osv.dev"}
