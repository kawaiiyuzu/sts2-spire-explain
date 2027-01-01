# -*- coding: utf-8 -*-
"""v6.0 补充：单人选牌奖励下面的通用选牌参考。

资料与联机选牌参考相同：card_guide.json（单人进阶 10 评分 + 卡牌效果整理的构筑方向、什么时候可以先不拿）。
只补充说明，不改变推荐。文字都在 card_guide.json 的 texts 里。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
_CACHE: dict[str, Any] | None = None


def _guide() -> dict[str, Any]:
    global _CACHE
    if _CACHE is None:
        for p in (_HERE.parent / "coop_data" / "card_guide.json", _HERE.parent.parent / "coop_data" / "card_guide.json"):
            if p.is_file():
                try:
                    _CACHE = json.loads(p.read_text(encoding="utf-8-sig"))
                    break
                except Exception:
                    _CACHE = {}
        if _CACHE is None:
            _CACHE = {}
    return _CACHE


def _texts() -> dict[str, str]:
    t = dict(_guide().get("texts") or {})
    coop = _HERE.parent / "coop_data" / "coop_texts.json"
    if not coop.is_file():
        coop = _HERE.parent.parent / "coop_data" / "coop_texts.json"
    try:
        adv = json.loads(coop.read_text(encoding="utf-8-sig")).get("advice") or {}
        for k, v in adv.items():
            if k.startswith("pick_ref_"):
                t.setdefault(k, v)
    except Exception:
        pass
    return t


def _fmt(tpl: str, **kv: Any) -> str:
    for k, v in kv.items():
        tpl = tpl.replace("{" + k + "}", str(v))
    return tpl


def _rating_text(v: Any) -> str:
    try:
        f = float(v)
    except Exception:
        return str(v)
    return ("%g" % f)


def build_pick_ref(exp: Any) -> dict[str, Any] | None:
    from . import reasons

    kind = str(getattr(exp, "kind", "") or "")
    if kind != "CARD_REWARD":
        return None
    cards = _guide().get("cards") or {}
    if not cards:
        return None
    t = _texts()
    beginner: list[str] = []
    expert: list[str] = []
    seen: set[str] = set()
    for a in getattr(exp, "ranked", []) or []:
        if not reasons.is_card(a):
            continue
        m = reasons.meta(a)
        k = str(m.get("card_key") or "").upper()
        if not k or k in seen:
            continue
        g = cards.get(k)
        if not isinstance(g, dict):
            continue
        seen.add(k)
        name = reasons.name(a).strip("「」")
        rating = g.get("rating")
        dirs = [str(x) for x in (g.get("direction") or []) if x]
        good = [str(x) for x in (g.get("good_for") or []) if x]
        avoid = str(g.get("avoid") or "")

        full: list[str] = []
        short: list[str] = []
        if rating is not None:
            s = _fmt(t.get("pick_ref_rating", "评分 {rating}"), rating=_rating_text(rating))
            full.append(s)
            short.append(s)
        if dirs:
            s = _fmt(t.get("direction", "构筑方向：{dirs}"), dirs="、".join(dirs))
            full.append(s)
            short.append(s)
        if good:
            full.append(_fmt(t.get("pick_ref_good", "{roles}"), roles="、".join(good)))
        if avoid:
            full.append(_fmt(t.get("avoid_label", "{avoid}"), avoid=avoid))
        sep = t.get("pick_ref_sep", "；")
        line = t.get("pick_ref_line", "{name}：{parts}")
        beginner.append(_fmt(line, name=name, parts=sep.join(full)))
        expert.append(_fmt(line, name=name, parts=sep.join(short)))
    if not beginner:
        return None
    return {
        "title": t.get("pick_ref_title_solo", "选牌参考（基于单人进阶 10 统计，只作参考，不改变上面的推荐）"),
        "beginner": beginner,
        "expert": expert,
    }
