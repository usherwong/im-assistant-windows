# -*- coding: utf-8 -*-
"""网络层的兜底与解释。

两个用处：
- without_proxy()：一次直连重试。代理端口在、但节点挂了的时候，直连（TUN）可能还通；
- explain()：把 SSL/握手的黑话翻译成能让人动手的话。
"""
from __future__ import annotations

import contextlib
import os

_PROXY_ENV = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")


_retry_blocked = False


def should_retry() -> bool:
    """直连重试只做一次：它要是不通，后面每条消息都别再多等一轮超时。"""
    return not _retry_blocked


def note_retry_failed() -> None:
    global _retry_blocked
    _retry_blocked = True


def has_proxy() -> bool:
    return any(os.environ.get(name) for name in _PROXY_ENV)


@contextlib.contextmanager
def without_proxy():
    """临时清掉代理环境变量，退出时原样恢复。"""
    saved = {name: os.environ.pop(name) for name in _PROXY_ENV if name in os.environ}
    try:
        yield
    finally:
        os.environ.update(saved)


def is_network_error(exc) -> bool:
    """只认 SSL/连接类的错误，别的（401、解析）不重试。"""
    text = f"{type(exc).__name__} {exc}".lower()
    marks = ("ssl", "eof", "handshake", "connection error", "connection reset",
             "timed out", "timeout", "remotedisconnected", "connectionerror",
             "temporary failure", "getaddrinfo")
    return any(mark in text for mark in marks)


def explain(exc) -> str:
    """给用户看的补充说明，接在原始错误后面。"""
    text = f"{type(exc).__name__} {exc}".lower()
    if "unexpected_eof" in text or "handshake" in text or "ssl" in text:
        return "（连不上海外节点：多半是 Clash 节点挂了或被干扰，换个节点再试）"
    if "timed out" in text or "timeout" in text:
        return "（超时：检查代理节点、或确认 TUN 是否正常）"
    if "getaddrinfo" in text or "name or service" in text:
        return "（域名解析失败：检查 DNS / 代理）"
    if "connection refused" in text:
        return "（连接被拒：代理端口没开，或服务端没启动）"
    return ""


if __name__ == "__main__":
    assert is_network_error(Exception("SSL: UNEXPECTED_EOF_WHILE_READING"))
    assert is_network_error(Exception("Request timed out"))
    assert not is_network_error(Exception("HTTP 401: API key rejected"))
    assert "节点" in explain(Exception("SSL: UNEXPECTED_EOF_WHILE_READING"))
    os.environ["HTTPS_PROXY"] = "http://127.0.0.1:1"
    with without_proxy():
        assert not has_proxy()
    assert has_proxy()
    print("netutil ok")
