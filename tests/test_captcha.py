"""本机 HTTP 回调使用真实连接；上游分支使用协议响应以避免反复撞酷安风控。"""

import json

import httpx
import pytest

from coolapk_mcp import captcha
from coolapk_mcp.captcha import CaptchaChallenge, CaptchaSession, parse_challenge
from coolapk_mcp.client import CoolapkClient, CoolapkError
from coolapk_mcp.config import AppConfig
from coolapk_mcp.throttle import RateLimiter
from coolapk_mcp import server


def test_parse_dynamic_challenge():
    challenge = parse_challenge({"messageExtra": json.dumps({
        "captchaId": "414e5c9btest", "captchaField": "",
    })})
    assert challenge == CaptchaChallenge(captchaId="414e5c9btest")
    assert parse_challenge({"messageExtra": "broken-json"}) is None
    assert parse_challenge({"captchaId": "</script>"}) is None
    assert parse_challenge({"captchaId": "good", "captchaField": "uid"}) is None


async def test_local_callback_rejects_foreign_origin_and_saves_token(tmp_path):
    path = tmp_path / "credential.json"
    session = CaptchaSession.start(CaptchaChallenge(captchaId="414e5c9btest"), path)
    try:
        async with httpx.AsyncClient(trust_env=False) as web:
            page = await web.get(session.url)
            assert page.status_code == 200
            assert 'const captchaId = "414e5c9btest";' in page.text
            assert page.headers["referrer-policy"] == "no-referrer"
            payload = {"token": "NEC:414e5c9b:human-result**", "field": "_override"}
            rejected = await web.post(session.url + "/complete", json=payload)
            assert rejected.status_code == 403
            assert not path.exists()
            origin = str(httpx.URL(session.url).copy_with(path=""))
            invalid = await web.post(session.url + "/complete", json={"token": "NEC:wrong:result"},
                                     headers={"Origin": origin})
            assert invalid.status_code == 400
            accepted = await web.post(session.url + "/complete", json=payload,
                                      headers={"Origin": origin})
            assert accepted.status_code == 204
            assert session.completed.is_set()
            assert captcha.load_credential(path).field == ""
    finally:
        session.close()


@pytest.mark.parametrize("field", ["", "_v2_post_token"])
async def test_challenge_callback_retry_and_silent_reuse(field, tmp_path, monkeypatch):
    monkeypatch.setattr(captcha, "CONFIG_DIR", tmp_path)
    config = AppConfig()
    config.uid, config.token, config.device_code = "10086", "login", "device"
    client = CoolapkClient(config)
    await client._client.aclose()
    calls = []

    def upstream(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(200, json={"code": 403, "message": "当前访问需要验证码",
                "messageStatus": "err_request_captcha_v2",
                "messageExtra": {"captchaId": "414e5c9btest", "captchaField": field}})
        assert request.url.params["id"] == "75327150"
        assert request.url.params["page"] in ("1", "2")
        if field:
            assert request.url.params[field] == "NEC:414e5c9b:human-result"
        if not field:
            assert "validate=NEC%3A414e5c9b%3Ahuman-result" in request.headers["cookie"]
        return httpx.Response(200, json={"data": [{"id": 1, "message": "comment"}]},
                              headers={"Set-Cookie": "SESSID=verified-session; Path=/; HttpOnly"})

    async def headers():
        return {}

    client._client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
    client._limiter = RateLimiter(min_interval=0)
    monkeypatch.setattr(client, "_build_headers", headers)
    try:
        with pytest.raises(CoolapkError) as error:
            await client.get("/v6/feed/replyList?id=75327150&page=1")
        assert error.value.kind == "captcha"
        assert error.value.captcha["captchaField"] == field
        with pytest.raises(CoolapkError):
            await client.get("/v6/feed/replyList?id=75327150&page=1")
        assert len(calls) == 1
        state = client.captcha_status(start=True)
        async with httpx.AsyncClient(trust_env=False) as web:
            url = state["url"]
            result = await web.post(url + "/complete", json={"token": "NEC:414e5c9b:human-result"},
                                   headers={"Origin": str(httpx.URL(url).copy_with(path=""))})
            assert result.status_code == 204
        assert await client.get("/v6/feed/replyList?id=75327150&page=1") == [{"id": 1, "message": "comment"}]
        assert await client.get("/v6/feed/replyList?id=75327150&page=2")
        assert len(calls) == 3
        assert client.captcha_status()["status"] == "credential_received"
        assert not client._blocked
        saved = captcha.load_credential(client._captcha_path)
        assert saved.token == "NEC:414e5c9b:human-result"

        def rejected_credential(request):
            calls.append(request)
            return httpx.Response(200, json={"message": "当前访问需要验证码",
                "messageStatus": "err_request_captcha_v2",
                "messageExtra": {"captchaId": "414e5c9btest", "captchaField": field}})

        await client._client.aclose()
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(rejected_credential))
        with pytest.raises(CoolapkError):
            await client.get("/v6/feed/replyList?id=75327150&page=3")
        assert len(calls) == 4
        assert not client._captcha_path.exists()
        with pytest.raises(CoolapkError):
            await client.get("/v6/feed/replyList?id=75327150&page=3")
        assert len(calls) == 4
        renewed = client.captcha_status(start=True)
        assert renewed["url"] != state["url"]
    finally:
        await client.close()


def test_credential_is_scoped_to_login_and_device(tmp_path, monkeypatch):
    monkeypatch.setattr(captcha, "CONFIG_DIR", tmp_path)
    config = AppConfig()
    config.uid, config.token, config.device_code = "1", "login", "device"
    original = captcha.credential_path(config)
    config.device_code = "another-device"
    assert captcha.credential_path(config) != original
    config.device_code, config.token = "device", "new-login"
    assert captcha.credential_path(config) != original


async def test_mcp_error_exposes_verification_step_without_token():
    @server._catch_api_error
    async def blocked():
        raise CoolapkError("当前访问需要验证码", kind="captcha",
                           captcha={"captchaId": "414e5c9btest", "captchaField": ""})

    result = json.loads(await blocked())
    assert result["captcha"]["captchaId"] == "414e5c9btest"
    assert "coolapk_captcha" in result["next_action"]
    assert "token" not in result
