# -*- coding: utf-8 -*-
"""心理博弈·深度解读（P2）：只喂证据片段和指标，让模型给一段克制的解读。

约束（和 docs/PSYCHOLOGY.md 一致）：
- 只根据给出的证据，不推测证据之外的事；
- 不做心理诊断，不给施压/操控建议；
- 输出是 JSON，解析失败就退回一段纯文本。
"""
from __future__ import annotations

import json
import re

try:
    from .jev_client import JevError, _api_key
    from .llm import chat
    from .providers import DRAFT_PROVIDERS, LLM_ENV
except ImportError:
    from jev_client import JevError, _api_key
    from llm import chat
    from providers import DRAFT_PROVIDERS, LLM_ENV

SYSTEM = (
    "你是沟通心理分析师，只根据用户给出的「证据片段」和「指标」解读对方的沟通状态。\n"
    "硬约束：\n"
    "- 只解读证据里出现的东西；证据没提的不要推测；\n"
    "- 不做心理诊断（不说抑郁、人格障碍之类）；\n"
    "- 不给施压、操控、欺骗类建议；建议只关于「自己怎么沟通」。\n"
    "只输出一个 JSON 对象：\n"
    '{"state": "观望", "energy": 62, "initiative": 35, "tone": "中性偏冷",\n'
    ' "reads": [{"cue": "原话片段", "meaning": "这句话说明什么"}],\n'
    ' "advice": ["最多两条，怎么沟通"]}\n'
    "state ∈ 主导/观望/回避/推进/抵触；energy、initiative 是 0-100 的整数。"
)


def build_prompt(psych: dict) -> str:
    evidence = psych.get("evidence") or []
    lines = [f"- 「{item.get('text', '')}」→ {item.get('read', '')}" for item in evidence]
    metrics = psych.get("metrics") or {}
    return ("对话里对方的表现（本地抽出来的证据）：\n" + ("\n".join(lines) or "- （没有明显线索）")
            + "\n\n本地指标：" + json.dumps(metrics, ensure_ascii=False)
            + "\n本地判断：" + json.dumps({k: psych.get(k) for k in
                                        ("position", "enthusiasm", "initiative", "hesitation",
                                         "distance", "valence")}, ensure_ascii=False))


def _parse(content: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", str(content or "").strip(), flags=re.MULTILINE).strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {"text": text}


def deep(psych: dict, provider: str = "deepseek", model: str | None = None,
         base_url: str | None = None, timeout: float = 40) -> dict:
    spec = DRAFT_PROVIDERS[provider]
    key = "ollama" if getattr(spec, "keyless", False) else _api_key(LLM_ENV)
    content = chat(spec.protocol, base_url or spec.base, key, model or spec.default,
                   SYSTEM, [build_prompt(psych)], temperature=0.4, max_tokens=600,
                   thinking=False, extra_body=None, headers=spec.headers, timeout=timeout)
    return _parse(content)


def to_text(data: dict) -> str:
    """把解读拼成界面上的几行；结构不对就原样显示。"""
    if not data:
        return ""
    if data.get("text"):
        return str(data["text"])[:300]
    parts = []
    state = data.get("state")
    if state:
        parts.append(f"状态：{state}")
    tone = data.get("tone")
    if tone:
        parts.append(f"语气：{tone}")
    for item in (data.get("reads") or [])[:3]:
        cue, meaning = item.get("cue"), item.get("meaning")
        if cue and meaning:
            parts.append(f"· 「{cue}」—— {meaning}")
    advice = [str(a) for a in (data.get("advice") or []) if str(a).strip()]
    if advice:
        parts.append("建议：" + "；".join(advice[:2]))
    return "\n".join(parts)[:400]


if __name__ == "__main__":
    psych = {"evidence": [{"text": "我回头看看", "read": "典型缓兵"}],
             "metrics": {"her_count": 5, "avg_len": 8},
             "position": "观望", "enthusiasm": 35, "initiative": 30,
             "hesitation": 40, "distance": "中", "valence": "中性"}
    prompt = build_prompt(psych)
    assert "我回头看看" in prompt and "观望" in prompt
    data = _parse('{"state":"观望","tone":"中性","reads":[{"cue":"回头看看","meaning":"没给时间点"}],"advice":["先给信息"]}')
    text = to_text(data)
    assert "状态：观望" in text and "先给信息" in text, text
    assert to_text({"text": "纯文本解读"}) == "纯文本解读"
    assert to_text({}) == ""
    print("psych_deep ok")
