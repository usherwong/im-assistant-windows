# -*- coding: utf-8 -*-
"""本机 Ollama：探测、列模型、安装提示。

只做三件事：
- probe()：11434 上有没有服务（有就顺带把模型列表拿回来）；
- list_models()：/api/tags；
- find_binary()/INSTALL_URL：没装的时候给引导。

不做「自动下载安装」——静默装第三方软件杀软会报毒，改成打开官网让用户自己点。
"""
from __future__ import annotations

import json
import os
import shutil
import urllib.error
import urllib.request

DEFAULT_BASE = "http://127.0.0.1:11434"
INSTALL_URL = "https://ollama.com/download"
PULL_HINT = "ollama pull qwen2.5:7b"


def _get(url: str, timeout: float = 1.5) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except (OSError, ValueError, urllib.error.URLError):
        return None


def list_models(base: str = DEFAULT_BASE, timeout: float = 1.5) -> list[str]:
    data = _get(base.rstrip("/") + "/api/tags", timeout)
    if not isinstance(data, dict):
        return []
    out = []
    for item in data.get("models") or []:
        name = str((item or {}).get("name") or "").strip()
        if name:
            out.append(name)
    return sorted(out)


def probe(base: str = DEFAULT_BASE, timeout: float = 1.5) -> dict:
    """探测本机 Ollama。返回 {found, base, models, binary}。

    found 为 False 时 models 空、binary 可能是路径（装了但没启动）。
    """
    base = (base or DEFAULT_BASE).rstrip("/")
    version = _get(base + "/api/version", timeout)
    models = list_models(base, timeout) if version else []
    if version:
        return {"found": True, "base": base, "models": models,
                "version": str(version.get("version") or ""), "binary": find_binary()}
    return {"found": False, "base": base, "models": [], "version": "", "binary": find_binary()}


def find_binary() -> str:
    """装了但没启动时，指给用户看它在哪（也用于判断“装了没”）。"""
    exe = shutil.which("ollama")
    if exe:
        return exe
    local = os.environ.get("LOCALAPPDATA") or ""
    candidates = [
        os.path.join(local, "Programs", "Ollama", "ollama.exe"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Ollama", "ollama.exe"),
    ]
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return ""


if __name__ == "__main__":
    result = probe(timeout=0.5)
    print("probe:", {k: result[k] for k in ("found", "base", "version")}, "models:", result["models"])
    assert isinstance(result["models"], list)
    assert find_binary() == "" or os.path.exists(find_binary())
    print("ollama ok")
