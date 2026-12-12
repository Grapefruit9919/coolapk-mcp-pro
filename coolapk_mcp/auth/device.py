"""设备码生成 — 数盟 ShuzlmID 设备码（2026-10-24 实测解锁 detail/replyList 风控）

设备码明文结构（9 字段，; 分隔，第 5-9 字段带前导空格）：
    ShuzlmID; ; ; ; {manufacturer}; {brand}; {model}; {display}; null
编码：base64(utf8) → 字符串反转 → 去 '='。

风控结论（实测矩阵）：
- 随机 UUID / 公共共享码：detail/replyList 触发 err_request_captcha_v2；
  公共共享码额外触发 -415"设备下登录账号过多"（多账号关联）
- 数盟 ShuzlmID 设备码 + 登录 Cookie：detail/replyList 直接放行（同 IP 生效）
- ShuzlmID 获取：root 设备读取官方 App 的
  /data/data/com.coolapk.market/shared_prefs/coolapk_preferences_v7.xml 中 SHUZILM_DID
- 机型参数取 getprop：ro.product.manufacturer/brand/model，display 用
  ro.build.display_id（为空可用 ro.build.version.incremental）
"""

import base64
import json
import re
import secrets
import time
import uuid
import zlib

import httpx


async def request_device_code(*, use_env_proxy: bool = False) -> str:
    """申请独立游客 DUID；只发送合成标识，不携带账号或本机硬件信息。"""
    key = b"xp7j@&!v5]2k#+3z{n9$q^r%[8f1*d4e:c>0l?m/6)yb-=w}"
    payload = {
        "DUv": "com.coolapk.market", "3mS": "v9.0.1", "AAA": "v1.0",
        "75c": "11e7b222083a4b732b4b14811f6fc05995a01415eb",
        "sfOo": secrets.token_hex(4).upper()[:7], "foO": secrets.token_hex(8)[:15],
        "2cO": f"{time.time_ns() / 1e9:.9f}", "w91": secrets.token_hex(16).upper(),
        "gEd": secrets.token_hex(16), "6yY": secrets.token_hex(32),
    }
    compressed = zlib.compress(json.dumps(payload, separators=(",", ":")).encode(), 6)
    body = bytes(value ^ key[i % len(key)] for i, value in enumerate(compressed))
    async with httpx.AsyncClient(timeout=20, trust_env=use_env_proxy,
                                 follow_redirects=False) as client:
        async with client.stream(
            "POST",
            "https://auni.telecome.cn/a/mdna/report?v=8.7&t=m&"
            "p=F9BD0FBDACFE80FCF34370FBCFEE1A98&r=5bb7efdd4c794f0e9563317b7802b995&n=0&l=2&h=0",
            content=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 8.1; TK Watch Build/OPM2.171019.012)",
                "Accept-Encoding": "identity",
            },
        ) as response:
            response.raise_for_status()
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw) > 65536:
                    raise ValueError("数盟响应超过大小限制")
    decoded = bytes(value ^ key[i % len(key)] for i, value in enumerate(raw))
    try:
        decoded = zlib.decompressobj().decompress(decoded, 65537)
    except zlib.error:
        pass  # 数盟也会返回未压缩的 JSON。
    if len(decoded) > 65536:
        raise ValueError("数盟解压响应超过大小限制")
    result = json.loads(decoded)
    device_id = result.get("n_a") if isinstance(result, dict) else None
    if not isinstance(device_id, str) or not re.fullmatch(r"DU[A-Za-z0-9_-]{8,126}", device_id):
        raise ValueError("数盟未返回有效设备 ID")
    plain = f"{device_id}; ; ; ; Xiaomi; Redmi; 23113RKC6C; AQ3A.250226.002; "
    return base64.b64encode(plain.encode()).decode()[::-1].replace("=", "")

# 旧公共设备码，仅留档对照（已因多账号风控被拉黑，勿再使用）
LEGACY_SHARED_DEVICE_CODE = (
    "AZmV2N4UzN0UmZ3kDOzEzYgsjMwAjL2IjMwUjMuE0MRFEI7MkMxITM4AjMyAyOp1GZlJFI7kWbvFWaYByO"
    "gsDI7AyOzYGO3okVq1GWOlEez8WYLlkWKVWbllzX3pUTjFTcjx2aPVFR"
)


def encode_device_code(
    shuzlm_id: str, manufacturer: str, brand: str, model: str, display: str
) -> str:
    """用真实数盟 ShuzlmID + 机型参数构造设备码（需与官方 App 所在设备一致）"""
    plain = f"{shuzlm_id}; ; ; ; {manufacturer}; {brand}; {model}; {display}; null"
    return base64.b64encode(plain.encode()).decode()[::-1].replace("=", "")


def decode_device_code(code: str) -> str:
    """还原设备码明文（调试用）"""
    rev = code[::-1]
    rev += "=" * (-len(rev) % 4)
    return base64.b64decode(rev).decode("utf-8", errors="replace")


def generate_device_code() -> str:
    """无数盟 ID 时的兜底：返回本安装独享 UUID（AppConfig 持久化，仅生成一次）。

    注意：UUID 设备码下 detail/replyList 会被验证码拦截（正文走作者动态回落），
    有条件请用 encode_device_code 构造数盟身份设备码。
    """
    return str(uuid.uuid4())
