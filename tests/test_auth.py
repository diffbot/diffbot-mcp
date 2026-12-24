"""OAuth via the Diffbot dashboard, with static Diffbot API tokens still accepted. No network."""

import functools
import time
from types import SimpleNamespace

import httpx
import httpx2
import pytest
from fastmcp.exceptions import ToolError
from starlette.testclient import TestClient

from diffbot_mcp import api, auth
from diffbot_mcp.server import mcp

OAUTH_ENV = {
    "DIFFBOT_OAUTH_ISSUER": "https://app.diffbot.com",
    "MCP_BASE_URL": "https://mcp.diffbot.com",
    "DIFFBOT_OAUTH_CLIENT_ID": "mcp-server",
    "DIFFBOT_OAUTH_CLIENT_SECRET": "secret",
}
GOOD_TOKEN = "dbat_good"
INITIALIZE = {
    "jsonrpc": "2.0", "id": 0, "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
}
CALL_EXTRACT = {
    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
    "params": {"name": "extract", "arguments": {"url": "https://example.com"}},
}
HEADERS = {"Accept": "application/json, text/event-stream"}


class FakeDashboard:
    """Stands in for the dashboard's introspection endpoint."""

    def __init__(self):
        self.calls = 0
        self.aud = ["https://mcp.diffbot.com/mcp"]

    def __call__(self, request):
        self.calls += 1
        assert request.url == "https://app.diffbot.com/oauth/introspect/"
        if b"token=" + GOOD_TOKEN.encode() not in request.content:
            return httpx2.Response(200, json={"active": False})
        data = {"active": True, "client_id": "claude", "scope": "mcp", "exp": int(time.time()) + 3600, "diffbot_token": "user-diffbot-token"}
        if self.aud is not None:
            data["aud"] = self.aud
        return httpx2.Response(200, json=data)


@pytest.fixture
def dashboard(monkeypatch):
    for key, value in OAUTH_ENV.items():
        monkeypatch.setenv(key, value)
    fake = FakeDashboard()
    provider = auth.build_auth()
    provider.token_verifier._http_client = httpx2.AsyncClient(transport=httpx2.MockTransport(fake))
    monkeypatch.setattr(mcp, "auth", provider)
    return fake


@pytest.fixture
def sent_tokens(monkeypatch):
    """Records the Diffbot API token each extract call sends upstream, through the real SDK client."""
    tokens = []

    def diffbot_api(request):
        tokens.append(request.url.params["token"])
        return httpx.Response(200, json={"objects": []})

    monkeypatch.delenv("DIFFBOT_TOKEN", raising=False)
    monkeypatch.delenv("DIFFBOT_API_TOKEN", raising=False)
    monkeypatch.setattr(api, "DiffbotAsync", functools.partial(api.DiffbotAsync, transport=httpx.MockTransport(diffbot_api)))
    return tokens


@pytest.fixture
def client(dashboard, sent_tokens):
    app = mcp.http_app(stateless_http=True, json_response=True)
    with TestClient(app) as test_client:
        yield test_client


def bearer(token):
    return {**HEADERS, "Authorization": f"Bearer {token}"}


def test_protected_resource_metadata(client):
    response = client.get("/.well-known/oauth-protected-resource/mcp")
    assert response.status_code == 200
    data = response.json()
    assert data["resource"] == "https://mcp.diffbot.com/mcp"
    assert [server.rstrip("/") for server in data["authorization_servers"]] == ["https://app.diffbot.com"]


def test_no_token_challenges_client(client):
    response = client.post("/mcp", json=INITIALIZE, headers=HEADERS)
    assert response.status_code == 401
    assert "resource_metadata=" in response.headers["www-authenticate"]


def test_invalid_oauth_token_rejected(client):
    response = client.post("/mcp", json=INITIALIZE, headers=bearer("dbat_expired"))
    assert response.status_code == 401


def test_oauth_token_uses_users_diffbot_token(client, sent_tokens):
    response = client.post("/mcp", json=CALL_EXTRACT, headers=bearer(GOOD_TOKEN))
    assert response.status_code == 200, response.text
    assert sent_tokens == ["user-diffbot-token"]


@pytest.mark.parametrize("aud", [["https://other.example.com/mcp"], "https://other.example.com/mcp"], ids=["list", "string"])
def test_wrong_audience_rejected(client, dashboard, aud):
    dashboard.aud = aud
    response = client.post("/mcp", json=INITIALIZE, headers=bearer(GOOD_TOKEN))
    assert response.status_code == 401


@pytest.mark.parametrize(
    "aud",
    [["https://mcp.diffbot.com/mcp/"], None, "https://mcp.diffbot.com/mcp"],
    ids=["trailing-slash", "no-resource-sent", "string"],  # RFC 7662 allows aud as a single string
)
def test_lenient_audience_accepted(client, dashboard, aud):
    dashboard.aud = aud
    assert client.post("/mcp", json=INITIALIZE, headers=bearer(GOOD_TOKEN)).status_code == 200


def test_static_bearer_token_still_works(client, sent_tokens):
    response = client.post("/mcp", json=CALL_EXTRACT, headers=bearer("legacy-token"))
    assert response.status_code == 200, response.text
    assert sent_tokens == ["legacy-token"]


def test_query_token_still_works(client, sent_tokens):
    response = client.post("/mcp?token=legacy-token", json=CALL_EXTRACT, headers=HEADERS)
    assert response.status_code == 200, response.text
    assert sent_tokens == ["legacy-token"]


def test_introspection_is_cached(client, dashboard):
    for _ in range(3):
        assert client.post("/mcp", json=INITIALIZE, headers=bearer(GOOD_TOKEN)).status_code == 200
    assert dashboard.calls == 1


def test_auth_disabled_without_issuer(monkeypatch):
    monkeypatch.delenv("DIFFBOT_OAUTH_ISSUER", raising=False)
    assert auth.build_auth() is None


@pytest.fixture
def token_env(monkeypatch, tmp_path):
    """No env token and no credentials file unless a test sets one; stdio path (no HTTP request)."""
    monkeypatch.delenv("DIFFBOT_API_TOKEN", raising=False)
    monkeypatch.delenv("DIFFBOT_TOKEN", raising=False)
    monkeypatch.setattr(api, "CREDENTIALS_PATH", tmp_path / "credentials")
    return monkeypatch


def test_api_token_env_preferred_over_legacy(token_env):
    token_env.setenv("DIFFBOT_API_TOKEN", "api-token")
    token_env.setenv("DIFFBOT_TOKEN", "legacy-token")
    assert api.resolve_token() == "api-token"


def test_api_token_env_alone(token_env):
    token_env.setenv("DIFFBOT_API_TOKEN", "api-token")
    assert api.resolve_token() == "api-token"


@pytest.mark.parametrize("api_value", [None, "", "   "], ids=["unset", "empty", "blank"])
def test_deprecated_diffbot_token_still_accepted(token_env, api_value):
    if api_value is not None:
        token_env.setenv("DIFFBOT_API_TOKEN", api_value)
    token_env.setenv("DIFFBOT_TOKEN", "legacy-token")
    assert api.resolve_token() == "legacy-token"


def test_env_beats_credentials_file(token_env, tmp_path):
    (tmp_path / "credentials").write_text("DIFFBOT_API_TOKEN=file-token\n")
    token_env.setenv("DIFFBOT_TOKEN", "legacy-token")
    assert api.resolve_token() == "legacy-token"


def test_credentials_file_fallback(token_env, tmp_path):
    (tmp_path / "credentials").write_text("# comment\nDIFFBOT_API_TOKEN='file-token'\n")
    assert api.resolve_token() == "file-token"


def test_missing_token_raises(token_env):
    with pytest.raises(ToolError, match="DIFFBOT_API_TOKEN"):
        api.resolve_token()


# --- hosted HTTP vs stdio token resolution ---------------------------------------

@pytest.fixture
def server_tokens(monkeypatch, tmp_path):
    """The server's own env and credentials-file tokens, which an anonymous HTTP caller must never use."""
    monkeypatch.setenv("DIFFBOT_API_TOKEN", "server-env-token")
    monkeypatch.delenv("DIFFBOT_TOKEN", raising=False)
    (tmp_path / "credentials").write_text("DIFFBOT_API_TOKEN=server-file-token\n")
    monkeypatch.setattr(api, "CREDENTIALS_PATH", tmp_path / "credentials")
    return monkeypatch


def fake_http_request(monkeypatch, headers=None, query_params=None):
    request = SimpleNamespace(headers=headers or {}, query_params=query_params or {})
    monkeypatch.setattr(api, "get_http_request", lambda: request)
    monkeypatch.setattr(api, "get_access_token", lambda: None)


def test_http_anonymous_does_not_fall_through(server_tokens):
    fake_http_request(server_tokens)
    with pytest.raises(ToolError, match="No Diffbot token on this request"):
        api.resolve_token()


def test_http_empty_bearer_does_not_fall_through(server_tokens):
    fake_http_request(server_tokens, headers={"Authorization": "Bearer   "})
    with pytest.raises(ToolError, match="No Diffbot token on this request"):
        api.resolve_token()


def test_http_bearer_and_query_token(server_tokens):
    fake_http_request(server_tokens, headers={"Authorization": "Bearer client"})
    assert api.resolve_token() == "client"
    fake_http_request(server_tokens, query_params={"token": "q"})
    assert api.resolve_token() == "q"


def test_stdio_uses_env_then_file(server_tokens):
    def no_request():
        raise RuntimeError("no active HTTP request")

    server_tokens.setattr(api, "get_http_request", no_request)
    assert api.resolve_token() == "server-env-token"
    server_tokens.delenv("DIFFBOT_API_TOKEN")
    assert api.resolve_token() == "server-file-token"


@pytest.fixture
def open_client(monkeypatch, sent_tokens, server_tokens):
    """Hosted HTTP server with OAuth off and server-side tokens configured."""
    monkeypatch.delenv("DIFFBOT_OAUTH_ISSUER", raising=False)
    monkeypatch.setattr(mcp, "auth", None)
    with TestClient(mcp.http_app(stateless_http=True, json_response=True)) as test_client:
        yield test_client


def test_open_http_anonymous_call_is_refused(open_client, sent_tokens):
    response = open_client.post("/mcp", json=CALL_EXTRACT, headers=HEADERS)
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["isError"] is True
    assert "No Diffbot token" in result["content"][0]["text"]
    assert sent_tokens == []


def test_open_http_bearer_token(open_client, sent_tokens):
    assert open_client.post("/mcp", json=CALL_EXTRACT, headers=bearer("client-token")).status_code == 200
    assert sent_tokens == ["client-token"]


def test_open_http_query_token(open_client, sent_tokens):
    assert open_client.post("/mcp?token=client-token", json=CALL_EXTRACT, headers=HEADERS).status_code == 200
    assert sent_tokens == ["client-token"]
