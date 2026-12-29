import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse

from gpt_researcher.config.config import Config
from gpt_researcher.llm_provider import GenericLLMProvider
from pdlc import app as product


ORIGIN = "https://pdlc.example.test"
SOCKET = "wss://pdlc.example.test/research/ws"
SUBJECT = "d9262257-3ca4-46da-a3fe-3f046821f77d"


@pytest.fixture
def client(monkeypatch, tmp_path):
    claims = {"applications": ["gpt-researcher"], "available": True, "presentation_id": SUBJECT}

    def owner(request):
        if request.url.path == "/oidc/token":
            params = parse_qs(request.content.decode())
            assert params["client_id"] == ["gpt-researcher"]
            assert params["redirect_uri"] == [ORIGIN + "/research/sso/callback"]
            assert len(params["code_verifier"][0]) == 64
            return httpx.Response(200, json={"access_token": "fixture-token", "expires_in": 900})
        if request.url.path == "/auth/me":
            assert request.headers["authorization"] == "Bearer fixture-token"
            if not claims["available"]:
                return httpx.Response(503)
            now = datetime.now(timezone.utc)
            return httpx.Response(200, json={
                "id": SUBJECT, "display_name": "PDLC test",
                "application_access": {
                    "schema_version": 1, "issuer": ORIGIN, "subject": SUBJECT,
                    "role": "user", "applications": claims["applications"],
                    "revision": 1, "enforced": True, "observed_at": now.isoformat(),
                    "expires_at": (now + timedelta(seconds=60)).isoformat(),
                },
            })
        if request.url.path == "/auth/v2/account/presentation":
            assert request.headers["authorization"] == "Bearer fixture-token"
            return httpx.Response(200, json={
                "id": claims["presentation_id"], "display_name": "Confirmed PDLC profile", "avatar_png": "eA==",
            })
        if request.url.path == "/api/v1/runtime/services":
            return httpx.Response(200, json={"services": [
                {"key": "gpt-researcher", "label": "GPT Researcher", "ui_url": ORIGIN + "/research/"},
                {"key": "wiki", "label": "Wiki", "ui_url": ORIGIN + "/wiki/"},
            ]})
        raise AssertionError(f"Unexpected owner request path: {request.url.path}")

    transport = httpx.AsyncClient(transport=httpx.MockTransport(owner))
    monkeypatch.setattr(product.httpx, "AsyncClient", lambda **options: transport)
    monkeypatch.setenv("PDLC_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("PDLC_AUTH_ISSUER", ORIGIN)
    monkeypatch.setenv("PDLC_AUTH_INTERNAL_ORIGIN", "http://auth")
    monkeypatch.setenv("PDLC_ADMIN_INTERNAL_ORIGIN", "http://admin")
    monkeypatch.setattr(product, "REPORTS", tmp_path)
    (tmp_path / "report.md").write_text("Report with citations.", encoding="utf-8")
    with TestClient(product.app, base_url=ORIGIN, follow_redirects=False) as browser:
        yield browser, claims


def start_login(browser):
    response = browser.get("/research/")
    assert response.status_code == 303
    assert response.headers["location"] == "/research/login"
    response = browser.get(response.headers["location"])
    assert response.status_code == 303
    authorize = urlsplit(response.headers["location"])
    assert authorize.path == "/oidc/authorize"
    params = parse_qs(authorize.query)
    assert params["code_challenge_method"] == ["S256"]
    assert len(params["nonce"][0]) == 43
    assert params["nonce"] != params["state"]
    return {"state": params["state"][0], "code": "fixture-code"}


def test_login_protects_report_and_uses_current_admission(client):
    browser, claims = client
    assert browser.get("/research/outputs/report.md").status_code == 401
    params = start_login(browser)
    response = browser.get("/research/sso/callback", params=params)
    assert response.status_code == 303
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "fixture-token" not in response.headers["set-cookie"]
    assert browser.get("/research/sso/callback", params=params).status_code == 400
    page = browser.get("/research/")
    assert page.status_code == 200
    assert 'data-platform-service="gpt-researcher"' in page.text
    assert 'data-platform-service="wiki"' not in page.text
    assert 'name="mcp_enabled"' not in page.text
    assert 'branding-bootstrap.js' in page.text
    assert '/admin/api/v1/runtime/branding' in page.text
    assert 'user-avatars.js' in page.text
    assert f'data-base-user-avatar="{SUBJECT}"' in page.text
    assert 'Confirmed PDLC profile' in page.text
    assert 'data:image/png;base64,eA==' in page.text
    assert 'method="post" action="/research/logout"' in page.text
    assert 'data-platform-header-slot="actions"' in page.text
    claims["presentation_id"] = "different-subject"
    unavailable = browser.get("/research/")
    assert unavailable.status_code == 200
    assert 'data-base-user-avatar=' not in unavailable.text
    assert 'Профиль недоступен' in unavailable.text
    output = browser.get("/research/outputs/report.md")
    assert output.status_code == 200
    assert output.headers["content-disposition"].startswith("attachment")

    claims["available"] = False
    assert browser.get("/research/outputs/report.md").status_code == 503
    claims["available"] = True
    claims["applications"] = []
    assert browser.get("/research/outputs/report.md").status_code == 403


def test_websocket_requires_origin_and_current_session(client):
    browser, _ = client
    with pytest.raises(WebSocketDenialResponse) as denial:
        with browser.websocket_connect(SOCKET, headers={"origin": ORIGIN}):
            pytest.fail("Anonymous socket was accepted")
    assert denial.value.status_code == 401

    assert browser.get("/research/sso/callback", params=start_login(browser)).status_code == 303
    with pytest.raises(WebSocketDenialResponse) as denial:
        with browser.websocket_connect(SOCKET, headers={"origin": "https://other.example.test"}):
            pytest.fail("Cross-origin socket was accepted")
    assert denial.value.status_code == 403

    with browser.websocket_connect(SOCKET, headers={"origin": ORIGIN}) as socket:
        socket.send_text("ping")
        assert socket.receive_text() == "pong"
        socket.send_text("start " + json.dumps({
            "task": "A test question", "report_type": "research_report", "tone": "Objective",
            "report_source": "local",
        }))
        assert socket.receive_json()["type"] == "error"


def test_logout_removes_product_binding(client):
    browser, _ = client
    assert browser.get("/research/sso/callback", params=start_login(browser)).status_code == 303
    assert browser.post("/research/logout", headers={"origin": "https://other.example.test"}).status_code == 403
    response = browser.post("/research/logout", headers={"origin": ORIGIN})
    assert response.status_code == 303
    assert response.headers["location"] == ORIGIN + "/oidc/logout?client_id=gpt-researcher"
    assert browser.get("/research/outputs/report.md").status_code == 401
    after_logout = browser.get("/research/login?logged_out=1")
    assert after_logout.status_code == 303
    assert urlsplit(after_logout.headers["location"]).path == "/oidc/authorize"


@pytest.mark.parametrize("stream", [False, True])
def test_ai_hub_chat_uses_the_current_output_limit(monkeypatch, stream):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://ai-hub:8191/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "ai-hub-fixture")
    provider, model = Config.parse_llm("pdlc_aihub:app-test")
    chat = GenericLLMProvider.from_provider(provider, model=model, max_tokens=300).llm
    options = {"stream_options": {"include_usage": True}} if stream else {}
    payload = chat._get_request_payload("Explain context managers", stream=stream, **options)
    assert payload == {
        "model": "app-test",
        "messages": [{"role": "user", "content": "Explain context managers"}],
        "stream": stream,
        "max_tokens": 300,
        **options,
    }
