# -*- coding: utf-8 -*-
"""读取可替换的卡牌效果数据，并按 explain_rules.json 里的规则归类。"""

from __future__ import annotations

import re
from typing import Any

from .data_loader import load_card_effects, load_explain_rules


def effect(key: str | None) -> dict[str, Any]:
    if not key:
        return {}
    return (load_card_effects().get("cards") or {}).get(str(key)) or {}


def effect_text(key: str | None, upgrade: int = 0) -> str:
    e = effect(key)
    if not e:
        return ""
    if upgrade and upgrade > 0:
        if e.get("upgrade_text"):
            return str(e["upgrade_text"])
        base = str(e.get("text") or "")
        return (base + "（升级后文本未收录，此处为未升级效果）") if base else ""
    return str(e.get("text") or "")


def card_roles(key: str | None, ctype: str | None = None) -> list[str]:
    rules = load_explain_rules()
    e = effect(key)
    ctype = ctype or e.get("type")
    if ctype in (rules.get("explain_v3", {}).get("dead_types") or []):
        return []
    out: list[str] = []
    text = str(e.get("text") or "")
    powers = set(e.get("powers") or [])
    for name, cfg in (rules.get("roles") or {}).items():
        hit = ctype in (cfg.get("types") or [])
        if not hit:
            hit = any(float(e.get(f) or 0) > 0 for f in cfg.get("fields") or [])
        if not hit:
            hit = bool(powers.intersection(cfg.get("powers") or []))
        if not hit and text:
            hit = any(re.search(p, text) for p in cfg.get("patterns") or [])
        if hit:
            out.append(name)
    return out


def unremovable_keyword(key: str | None) -> str:
    """按可替换数据里的 keywords 判断卡牌是否无法删除。"""
    if not key:
        return ""
    keywords = effect(key).get("keywords") or []
    wanted = (load_explain_rules().get("unremovable") or {}).get("keywords") or []
    for k in wanted:
        if k in keywords:
            return str(k)
    return ""


def route(point_type: str | None) -> dict[str, Any]:
    return (load_card_effects().get("routes") or {}).get(str(point_type or "")) or {}


def sentence(text: str) -> str:
    text = text.strip()
    if not text:
        return text
    return text if text[-1] in "。！？；" else text + "。"


def clause(text: str) -> str:
    text = text.strip()
    if text.endswith("）（升级后文本未收录，此处为未升级效果）") or text.endswith("（升级后文本未收录，此处为未升级效果）"):
        return text.rstrip("。")
    return text.strip().rstrip("。；").replace("。 ", "，").replace(" ", "")
