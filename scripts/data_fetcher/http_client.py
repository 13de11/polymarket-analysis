#!/usr/bin/env python3
"""
HTTP 请求客户端 - 包含重试、超时、SSL 和 gzip 解压处理
"""

import gzip
import json
import time
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

from .config import USER_AGENT


def build_ssl_context() -> ssl.SSLContext:
    """创建忽略证书验证的 SSL 上下文（用于自签名或内网环境）"""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _decode_body(raw: bytes, content_encoding: Optional[str], errors: str = 'strict') -> str:
    """
    把响应体解成文本。

    Gamma API 对 limit > 50 的 /events 分页只返回 gzip 内容；urllib 不会自动
    解压，因此这里按「响应头 + gzip 魔数」判断并手动解压。
    兼容代理已提前解压的情况（响应头标了 gzip、内容其实已是明文时按原文处理）。
    """
    marked = bool(content_encoding and 'gzip' in content_encoding.lower())
    is_gzip = raw[:2] == b'\x1f\x8b'
    if marked or is_gzip:
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError):
            if is_gzip:
                raise
    return raw.decode('utf-8', errors=errors)


def get_json(
    url: str,
    params: Optional[dict] = None,
    retries: int = 5,
    retry_delay: float = 2.0,
    timeout: float = 30.0,
    max_retries: int = None,
    base_delay: float = None,
) -> Any:
    """
    发送 GET 请求并返回 JSON 解析结果

    参数:
        url: 请求 URL
        params: URL 查询参数（会被自动编码）
        retries: 最大重试次数（默认 5）
        retry_delay: 重试基础延迟（秒），实际延迟会递增
        timeout: 超时时间（秒）
        max_retries: 兼容旧调用的别名（优先级高于 retries）
        base_delay: 兼容旧调用的别名（优先级高于 retry_delay）

    返回:
        JSON 解析后的 Python 对象（dict 或 list）
    """
    # 兼容旧参数名
    if max_retries is not None:
        retries = max_retries
    if base_delay is not None:
        retry_delay = base_delay

    if params:
        query = urllib.parse.urlencode(params)
        url = f"{url}?{query}"

    # Gamma API 对 limit > 50 的 /events、/events/keyset 分页强制要求客户端
    # 声明支持 gzip，否则直接返回 HTTP 406 gzip_required。
    headers = {
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
        "User-Agent": USER_AGENT,
    }
    last_error = ""

    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers, method="GET")
            ctx = build_ssl_context()
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                raw = resp.read()
                text = _decode_body(raw, resp.headers.get('Content-Encoding'))
            if not text.strip():
                return None
            return json.loads(text)
        except urllib.error.HTTPError as e:
            # 读取错误详情（错误响应也可能是 gzip 压缩的）
            try:
                detail = _decode_body(
                    e.read(), e.headers.get('Content-Encoding'), errors='replace'
                )[:2000]
            except (OSError, EOFError):
                detail = '<错误响应体无法解压>'
            last_error = f"HTTP {e.code}: {detail}"
            # 只在可重试的状态码下重试
            if e.code not in {408, 429, 500, 502, 503, 504}:
                break
        except (OSError, EOFError, UnicodeDecodeError, json.JSONDecodeError) as e:
            # OSError 覆盖 URLError / TimeoutError / SSL 错误 / gzip 解压失败
            last_error = repr(e)
        if attempt < retries:
            time.sleep(retry_delay * attempt)

    raise RuntimeError(f"GET {url} failed: {last_error}")
