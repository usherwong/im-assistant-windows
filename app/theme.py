# -*- coding: utf-8 -*-
"""主题：两套调色板（浅色 / 科技深色），默认深色。

界面里原来散着一堆写死的颜色，这里收成一份语义化的表：
bg / card / border / heading / title / body / muted / accent / green / danger / warning …

切换主题要重启（很多控件在构造时就把颜色吃进去了），所以设置里改完只落盘、提示重启。
"""
from __future__ import annotations

LIGHT = {
    "dark": False,
    "bg": "#f5f7f6",          # 窗口底色
    "card": "#ffffff",        # 卡片底
    "card_accent": "#edf7f0",  # 强调卡片
    "border": "#dce3de",      # 窗口/卡片描边
    "heading": "#24382d",     # 页面大标题
    "brand": "#233c2f",       # 标题栏品牌字
    "title": "#304c3c",       # 分区小标题
    "body": "#42574a",        # 正文
    "muted": "#68776f",       # 次要文字
    "accent": "#18794e",      # 主色（按钮/开关）
    "green": "#18794e",
    "danger": "#b44832",
    "warning": "#996819",
    "warning_text": "#93611d",
    "on_accent": "#ffffff",
}

DARK = {
    "dark": True,
    "bg": "#0b0f1a",          # 深海军蓝
    "card": "#121a2b",        # 卡片
    "card_accent": "#101d2e",  # 强调卡片（带一点青）
    "border": "#1e2a44",      # 细描边
    "heading": "#e6edf7",
    "brand": "#dbe7f7",
    "title": "#9fc2ef",       # 分区标题：偏青蓝，科技感
    "body": "#c7d3e6",
    "muted": "#8a9bb5",
    "accent": "#38bdf8",      # 青
    "green": "#22c55e",
    "danger": "#ef4444",
    "warning": "#f59e0b",
    "warning_text": "#fbbf24",
    "on_accent": "#0b0f1a",
}

THEMES = {"dark": DARK, "light": LIGHT}
NAMES = {"dark": "科技深色", "light": "浅色"}
DEFAULT = "dark"


def get(name: str | None) -> dict:
    return THEMES.get((name or "").strip().lower(), THEMES[DEFAULT])


def current_name() -> str:
    try:
        from app import settings
        return settings.theme()
    except Exception:
        return DEFAULT


P = get(current_name())  # 构造界面时读这个；切换主题后重启生效


if __name__ == "__main__":
    assert get("dark")["bg"] == "#0b0f1a"
    assert get("light")["bg"] == "#f5f7f6"
    assert get("nonsense") is DARK      # 不认识的当默认（深色）
    assert set(DARK) == set(LIGHT)      # 两套键必须对齐，少一个就是界面某处没颜色
    print("theme ok:", NAMES[DEFAULT])
