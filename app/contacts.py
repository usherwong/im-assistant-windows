# -*- coding: utf-8 -*-
"""从对话里抽「可建档信息」并增量写回对方档案。

只抽**明确的**东西：邮箱、手机号、微信号、@用户名。抽到就自动写：
- 字段空着 → 直接填；
- 已有值且不同 → 不覆盖，追加到备注里并带日期（"增量加"）。
宁可漏，不要错：这些都是正则，能解释、不联网、不花钱。
"""
from __future__ import annotations

import re
from datetime import datetime

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE_CN = re.compile(r"(?<!\d)(1[3-9]\d{9})(?!\d)")
_PHONE_INTL = re.compile(r"(?<!\d)(\+\d{1,3}[\d\s-]{6,14}\d)(?!\d)")
_WECHAT = re.compile(r"(?:微信|wechat|weixin)(?:号|id)?\s*[:：]?\s*([A-Za-z][A-Za-z0-9_-]{4,19})", re.I)
_AT_NAME = re.compile(r"(?<![\w@])@([A-Za-z][A-Za-z0-9_]{3,31})")
_USERNAME_HINT = re.compile(r"(?:用户名|账号|帐号|username|account)\s*[:：]?\s*([A-Za-z][A-Za-z0-9_.-]{2,31})", re.I)


def extract(text: str) -> dict:
    """一段文字 → {"email":…, "phone":…, "username":…}；没有的键不出现。"""
    text = str(text or "")
    found: dict = {}
    email = _EMAIL.search(text)
    if email:
        found["email"] = email.group(0)
    phone = _PHONE_CN.search(text) or _PHONE_INTL.search(text)
    if phone:
        found["phone"] = re.sub(r"[\s-]", "", phone.group(1))
    name = _WECHAT.search(text) or _USERNAME_HINT.search(text) or _AT_NAME.search(text)
    if name:
        found["username"] = name.group(1)
    return found


def merge(chat: str, text: str, store) -> list[str]:
    """把抽到的字段写回档案，返回这次写进去的说明（给界面提示用）。

    store = app.roles 模块（传进来避免循环 import）。空字段直接填，冲突追加备注。
    """
    found = extract(text)
    if not found:
        return []
    row = store.contact(chat) or {}
    updates, notes = {}, []
    today = datetime.now().strftime("%Y-%m-%d")
    labels = {"email": "邮箱", "phone": "电话", "username": "用户名"}
    for key, value in found.items():
        old = str(row.get(key) or "").strip()
        if not old:
            updates[key] = value
            notes.append(f"{labels[key]} {value}")
        elif old.lower() != value.lower():
            stamp = f"{today} 对话里出现另一个{labels[key]}：{value}"
            if stamp not in str(row.get("notes") or ""):
                existing = str(row.get("notes") or "").strip()
                updates["notes"] = (existing + "\n" + stamp).strip() if existing else stamp
                notes.append(f"备注 + {labels[key]} {value}")
    if updates:
        store.upsert_contact(chat, **updates)
    return notes


def touch(chat: str, store) -> None:
    """标记最近联系时间（任何新消息都算一次接触）。"""
    row = store.contact(chat) or {}
    follow = dict(row.get("follow_up") or {})
    follow["last_touch"] = datetime.now().strftime("%Y-%m-%d")
    store.upsert_contact(chat, follow_up=follow)


if __name__ == "__main__":
    got = extract("我邮箱是 wang.yin@example.com，微信 wang_yin88")
    assert got["email"] == "wang.yin@example.com" and got["username"] == "wang_yin88", got
    assert extract("电话 13812345678，随时联系")["phone"] == "13812345678"
    assert extract("我的 telegram 是 @dustin_hol")["username"] == "dustin_hol"
    assert extract("用户名：john_doe")["username"] == "john_doe"
    assert extract("今天天气不错") == {}
    assert extract("订单号 20231201") == {}  # 不会把普通数字当手机号
    print("contacts ok")
