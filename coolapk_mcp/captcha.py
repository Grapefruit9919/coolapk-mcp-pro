"""独立的本机易盾验证页；普通 API 调用不打开窗口。"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from coolapk_mcp.config import CONFIG_DIR, AppConfig, restrict_to_owner


class CaptchaChallenge(BaseModel):
    captchaId: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")
    captchaField: str = Field(default="", pattern=r"^(?:_[a-zA-Z0-9_]{0,63})?$")


def parse_challenge(response: dict) -> CaptchaChallenge | None:
    extra = response.get("messageExtra") or response.get("extra") or response
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except json.JSONDecodeError:
            return None
    try:
        return CaptchaChallenge.model_validate(extra)
    except ValidationError:
        return None


class CaptchaCredential(BaseModel):
    token: str = Field(pattern=r"^(?:NEC:[a-zA-Z0-9_-]{1,8}:[!-~]+)?$", max_length=4096)
    field: str = Field(default="", pattern=r"^(?:_[a-zA-Z0-9_]{0,63})?$")


def save_credential(path: Path, credential: CaptchaCredential) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.touch(mode=0o600, exist_ok=True)
    restrict_to_owner(temporary)
    temporary.write_text(credential.model_dump_json(), encoding="utf-8")
    temporary.replace(path)


def credential_path(config: AppConfig) -> Path:
    # 验证凭证只在同一账号、设备和登录态内复用，换账号不继承。
    identity = "\0".join((config.uid, config.device_code, config.token, config.desktop_cookie))
    return CONFIG_DIR / f"captcha-{hashlib.sha256(identity.encode()).hexdigest()[:24]}.json"


def load_credential(path: Path) -> CaptchaCredential | None:
    try:
        return CaptchaCredential.model_validate_json(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValidationError):
        return None


@dataclass
class CaptchaSession:
    server: ThreadingHTTPServer
    url: str
    challenge: CaptchaChallenge
    completed: threading.Event
    credential: CaptchaCredential | None = None

    @classmethod
    def start(cls, challenge: CaptchaChallenge, path: Path) -> CaptchaSession:
        secret = secrets.token_urlsafe(24)
        page = files("coolapk_mcp").joinpath("captcha.html").read_text(encoding="utf-8")
        page = page.replace("__CAPTCHA_ID__", json.dumps(challenge.captchaId))

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass  # 不把回调地址或凭证写入 MCP 的 stdout/stderr。

            def do_GET(self) -> None:
                if self.path != f"/{secret}":
                    self.send_error(404)
                    return
                content = page.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(content)

            def do_POST(self) -> None:
                if self.path != f"/{secret}/complete":
                    self.send_error(404)
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 8192:
                        raise ValueError("invalid body size")
                    body = self.rfile.read(length)
                    if self.headers.get("Origin") != origin:
                        self.send_error(403)
                        return
                    credential = CaptchaCredential.model_validate_json(body)
                    if not credential.token.startswith(f"NEC:{challenge.captchaId[:8]}:"):
                        raise ValueError("wrong captcha ID")
                except ValueError:
                    self.send_error(400)
                    return
                credential.field = challenge.captchaField
                save_credential(path, credential)
                session.credential = credential
                session.completed.set()
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        origin = f"http://127.0.0.1:{server.server_port}"
        session = cls(server, f"{origin}/{secret}", challenge, threading.Event())
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return session

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
