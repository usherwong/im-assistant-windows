# -*- coding: utf-8 -*-
"""自主聊天：按主题自动回复，节奏像人。

纯逻辑，不碰 Qt。main 负责把"分析结果"递进来、到点执行发送；这里只管：
主题、上限、节奏、什么时候该发、什么时候该停。

节奏公式（秒）：
    阅读 = min(8, 对方字数 × 0.12)
    打字 = 1.2 + 回复字数 × 0.085
    等待 = (阅读 + 打字) × 抖动(0.7~1.5) × 节奏倍率
    10% 概率额外加 30~180 秒（走开一下）
"""
from __future__ import annotations

import random
import time

PACE = {"自然": 1.0, "快一点": 0.7, "慢一点": 1.35}
UNITS = ("条", "分钟")


class AutoChat:
    def __init__(self):
        self.active = False
        self.chat = ""
        self.topic = ""
        self.limit = 22
        self.unit = "条"
        self.pace = 1.0
        self.sent = 0
        self.started = 0.0
        self.deadline = 0.0
        self.due_at = 0.0
        self.pending = ""
        self.reason = ""
        self.marker = None  # 回过哪条对方消息（用来防止同一条重复发）

    # ── 生命周期 ────────────────────────────────────────────────────────
    def start(self, chat: str, topic: str, limit: int, unit: str, pace_name: str) -> None:
        self.active = True
        self.chat = chat
        self.topic = topic.strip()
        self.limit = max(1, int(limit))
        self.unit = unit if unit in UNITS else "条"
        self.pace = PACE.get(pace_name, 1.0)
        self.sent = 0
        self.started = time.time()
        self.deadline = self.started + self.limit * 60 if self.unit == "分钟" else 0.0
        self.due_at = 0.0
        self.pending = ""
        self.reason = ""
        self.marker = None

    def stop(self, reason: str = "") -> None:
        self.active = False
        self.pending = ""
        self.reason = reason

    # ── 状态判断 ────────────────────────────────────────────────────────
    def exhausted(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        if not self.active:
            return True
        if self.unit == "条" and self.sent >= self.limit:
            return True
        if self.unit == "分钟" and self.deadline and now >= self.deadline:
            return True
        return False

    def remaining(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        if self.unit == "条":
            return max(0, self.limit - self.sent)
        return max(0, int((self.deadline - now) // 60) + 1) if self.deadline else 0

    def summary(self, now: float | None = None) -> str:
        now = time.time() if now is None else now
        if self.unit == "条":
            return f"已发 {self.sent}/{self.limit} 条"
        left = max(0, int((self.deadline - now) // 60))
        return f"已发 {self.sent} 条 · 还剩 {left} 分钟"

    # ── 排期 ────────────────────────────────────────────────────────────
    def delay_for(self, reply: str, her_len: int, away: bool = True) -> float:
        read = min(8.0, max(0.0, her_len) * 0.12)
        typing = 1.2 + len(str(reply or "")) * 0.085
        jitter = random.uniform(0.7, 1.5)
        wait = (read + typing) * jitter * self.pace
        if away and random.random() < 0.10:
            wait += random.uniform(30, 180)
        return max(1.5, round(wait, 1))

    def schedule(self, reply: str, her_len: int, now: float | None = None) -> float:
        """安排下一句；返回要等多少秒。"""
        now = time.time() if now is None else now
        self.pending = str(reply or "").strip()
        wait = self.delay_for(self.pending, her_len)
        if self.unit == "分钟" and self.deadline:
            wait = min(wait, max(1.5, self.deadline - now))
        self.due_at = now + wait
        return wait

    def ready(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return bool(self.active and self.pending and now >= self.due_at)

    def take(self) -> str:
        text, self.pending = self.pending, ""
        return text

    def count_sent(self) -> None:
        self.sent += 1


if __name__ == "__main__":
    ac = AutoChat()
    ac.start("zhaomm", "聊机会", 22, "条", "自然")
    assert ac.remaining() == 22
    short = ac.delay_for("行", 3, away=False)
    long = ac.delay_for("我这边手上有个新能源的机会，跟你现在方向挺配", 25, away=False)
    assert 1.5 <= short <= 6, short
    assert long > short, (short, long)
    assert ac.schedule("行", 3) > 0 and ac.ready() is False
    ac.due_at = time.time() - 1
    assert ac.ready() is True and ac.take() == "行"
    for _ in range(22):
        ac.count_sent()
    assert ac.exhausted() is True

    timed = AutoChat()
    timed.start("a", "t", 1, "分钟", "快一点")
    assert timed.exhausted(time.time() + 61) is True
    print("autochat ok")
