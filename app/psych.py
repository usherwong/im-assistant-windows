# -*- coding: utf-8 -*-
"""心理博弈（心灵捕手）：从对话里读**对方**的热情、主动性、语气距离、情绪、迟疑和心理位置。

原则（见 docs/PSYCHOLOGY.md）：
- 只用可观察的语言线索，每条结论都带原话证据；
- 不做心理诊断，不推测证据之外的事；
- 只给"怎么沟通"的建议，不给施压话术。

知识库内置在 CUES 里；用户可以在数据目录放一份 `psych_kb.json` 覆盖（改了不用重装）。
"""
from __future__ import annotations

import json
import os
import re

try:
    from .metrics import summarize as _metrics
except ImportError:  # 脚本直跑
    from metrics import summarize as _metrics

# 每类线索：正则、权重、解读。权重是"这条线索有多强"，不是分值。
CUES = {
    "warm": [
        (r"哈哈|嘿嘿|嘻嘻|🤣|😂", 0.5, "情绪外露，比较放松"),
        (r"呀|啦|呢|嘛|～|~", 0.2, "语气软化"),
        (r"！|!{2,}", 0.3, "语气加强"),
        (r"谢谢|感谢|辛苦|麻烦你了", 0.2, "客气/认可"),
        (r"好的|没问题|可以|行|收到", 0.15, "配合"),
    ],
    "cold": [
        (r"^(嗯|哦|行吧|随便|无所谓|知道了)$", 0.5, "冷淡或敷衍"),
        (r"再说吧|再看看|回头再说|改天|等通知", 0.5, "典型缓兵，没有时间点"),
        (r"忙|没空|不方便|在开会", 0.25, "推脱或确实忙"),
        (r"随便|都行|看你", 0.2, "不表态"),
    ],
    "hedge": [
        (r"可能|也许|大概|应该|尽量|差不多|看情况|估计", 0.4, "留有余地"),
        (r"不过|但是|其实|只是|倒是", 0.2, "有保留意见"),
        (r"如果我|要是有|到时候看", 0.25, "条件式答应"),
    ],
    "positive": [
        (r"挺好|不错|开心|顺利|喜欢|有意思|期待", 0.5, "正向情绪"),
    ],
    "negative": [
        (r"(?<!麻)烦|累|难受|压力|加班|吵架|糟糕|焦虑|委屈", 0.5, "负向情绪"),
    ],
    "close": [
        (r"咱|一起|下次|改天|见面|碰个面", 0.4, "拉近距离"),
    ],
    "distant": [
        (r"您|贵司|贵方|请|麻烦您", 0.4, "保持距离"),
    ],
    "propose": [
        (r"(下周|明天|后天|周[一二三四五六日]|这周|这个月).{0,12}(见|聊|谈|发|给|安排|约)", 0.6, "主动给时间/动作"),
        (r"我(来|去|发|准备|安排|联系)", 0.4, "主动承担"),
    ],
    "decline": [
        (r"不用了|不需要|别再|不想|暂时不考虑|到此为止", 0.8, "明确拒绝"),
    ],
}

_DIM_LABELS = {
    "enthusiasm": ("热情", "冷", "中", "热"),
    "initiative": ("主动", "低", "中", "高"),
    "distance": ("语气", "远", "中", "近"),
    "valence": ("情绪", "负向", "中性", "正向"),
    "hesitation": ("迟疑", "低", "中", "高"),
    "position": ("位置", "回避", "观望", "推进"),
}


def _load_kb() -> dict:
    """默认用内置 CUES；数据目录里有 psych_kb.json 就用它覆盖（改词表不用重装）。"""
    try:
        from app.settings import data_dir
        path = os.path.join(data_dir(), "psych_kb.json")
    except Exception:
        path = ""
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("cues"):
                return {key: [tuple(item) for item in value]
                        for key, value in data["cues"].items()}
        except (OSError, ValueError):
            pass
    return CUES


def _clamp(value: float, low: float = 0, high: float = 100) -> int:
    return int(max(low, min(high, round(value))))


def _band(value: float, low: int, high: int) -> str:
    return "低" if value < low else ("高" if value >= high else "中")


def _hits(text: str, cues: dict) -> list[tuple[str, float, str]]:
    out = []
    for group, items in cues.items():
        for pattern, weight, read in items:
            found = re.findall(pattern, text)
            if found:
                out.append((group, weight * min(3, len(found)), read))
    return out


def analyze(history: list, times: list | None = None) -> dict:
    """history: [(who, text, name?)]；返回心理博弈卡片需要的全部字段。"""
    kb = _load_kb()
    her = [str(item[1] or "") for item in history if item[0] == "her"]
    if not her:
        return {}
    metrics = _metrics(history, times) if times else _metrics(history)

    counts: dict[str, float] = {}
    evidence: list[dict] = []
    per_message: list[int] = []
    for text in her:
        hits = _hits(text, kb)
        warm = sum(w for g, w, _ in hits if g in ("warm", "positive", "close", "propose"))
        cold = sum(w for g, w, _ in hits if g in ("cold", "negative", "decline", "distant", "hedge"))
        per_message.append(_clamp(50 + 45 * warm - 45 * cold))
        for group, weight, read in hits:
            counts[group] = counts.get(group, 0) + weight
            if len(evidence) < 6:
                snippet = text.strip()
                evidence.append({"text": snippet[:40], "read": read})

    n = max(1, len(her))
    avg_len = metrics.get("avg_len") or 0
    q_ratio = metrics.get("question_ratio") or 0

    enthusiasm = _clamp(
        45 + 60 * min(1.0, counts.get("warm", 0) / n)
        + 20 * min(1.0, counts.get("positive", 0) / n)
        - 55 * min(1.0, counts.get("cold", 0) / n)
        + (12 if avg_len >= 20 else (-10 if avg_len <= 5 else 0)))
    initiative = _clamp(
        35 + 50 * min(1.0, counts.get("propose", 0) / n) + 45 * q_ratio
        + 10 * min(1.0, (metrics.get("her_count") or 0) / 6) - 10)
    hesitation = _clamp(100 * min(1.0, counts.get("hedge", 0) / n) * 1.4)
    distance_score = counts.get("close", 0) - counts.get("distant", 0)
    valence_score = counts.get("positive", 0) - counts.get("negative", 0)

    if counts.get("decline", 0) > 0:
        position = "回避"
    elif counts.get("propose", 0) > 0 and hesitation < 40:
        position = "推进"
    elif q_ratio >= 0.25 or hesitation >= 30:
        position = "观望"
    elif avg_len >= 20 and initiative >= 60:
        position = "主导"
    else:
        position = "观望"

    distance = "近" if distance_score >= 0.3 else ("远" if distance_score <= -0.3 else "中")
    valence = "正向" if valence_score > 0.4 else ("负向" if valence_score < -0.4 else "中性")

    advice = []
    if position == "观望":
        advice.append("先给具体信息，别催决定")
    if hesitation >= 40:
        advice.append("对方在留余地，别追问承诺")
    if enthusiasm <= 35:
        advice.append("回复偏短，先降频，别刷屏")
    if distance == "远":
        advice.append("用词偏客气，先别急着拉近")
    if valence == "负向":
        advice.append("情绪偏负，先接住再谈事")
    if position == "推进":
        advice.append("对方在给动作，顺势定下一步")

    return {
        "enthusiasm": enthusiasm,
        "initiative": initiative,
        "hesitation": hesitation,
        "distance": distance,
        "valence": valence,
        "position": position,
        "evidence": evidence[:4],
        "advice": advice[:2],
        "trend": per_message[-8:],
        "metrics": {k: metrics.get(k) for k in ("her_count", "avg_len", "question_ratio")},
    }


def to_portrait(psych: dict) -> dict:
    """给画像用的迷你快照：只留结论和最有力的两条证据。"""
    if not psych:
        return {}
    return {
        "state": psych.get("position", ""),
        "distance": psych.get("distance", ""),
        "valence": psych.get("valence", ""),
        "hesitation": psych.get("hesitation"),
        "enthusiasm": psych.get("enthusiasm"),
        "evidence": [item.get("text", "") for item in (psych.get("evidence") or [])[:2]],
        "advice": list(psych.get("advice") or [])[:2],
    }


def to_text(psych: dict) -> str:
    """界面用的一行摘要（证据和建议另画）。"""
    if not psych:
        return ""
    return (f"热情 {psych['enthusiasm']} ｜ 主动 {psych['initiative']} ｜ "
            f"语气 {psych['distance']} ｜ 情绪 {psych['valence']} ｜ "
            f"迟疑 {psych['hesitation']} ｜ 位置 {psych['position']}")


if __name__ == "__main__":
    warm = [("her", "哈哈 这个挺有意思的！我这周三四都有空，可以见一面"),
            ("me", "那太好了"),
            ("her", "我发你个时间，咱们碰个面聊聊")]
    got = analyze(warm)
    assert got["enthusiasm"] >= 55 and got["position"] == "推进", got
    assert got["distance"] in ("近", "中")

    cold = [("her", "嗯"), ("her", "再说吧"), ("her", "忙")]
    c = analyze(cold)
    assert c["enthusiasm"] <= 45, c
    assert c["position"] in ("观望", "回避"), c
    assert any("缓兵" in e["read"] or "冷淡" in e["read"] for e in c["evidence"]), c["evidence"]

    distant = [("her", "麻烦您了，我们会内部评估一下")]
    d = analyze(distant)
    assert d["distance"] == "远", d
    assert any("距离" in e["read"] for e in d["evidence"]), d["evidence"]

    assert analyze([]) == {}
    print("psych ok")
