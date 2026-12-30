# -*- coding: utf-8 -*-
"""解释事件、商店、营地等选项；只解释官方推荐。"""
from __future__ import annotations

import re
from typing import Any

from .deck_assess import DeckAssessment, gaps
from .effects import clause, sentence
from .options import load_options


def applies(a: Any) -> bool:
    if a is None or a.label is None:
        return False
    m = a.label.meta or {}
    return bool(m.get("option_info")) and m.get("card_id") is None


def _name(a: Any) -> str:
    return str(a.label.title)


def describe_option(a: Any) -> str:
    data = load_options()
    t = data["text"]
    info = a.label.meta["option_info"]
    eff = info.get("effect") or t["no_effect"]
    return f"「{_name(a)}」：{sentence(clause(eff))}"


def price_line(a: Any, d: DeckAssessment) -> str:
    info = (a.label.meta or {}).get("option_info") or {}
    price = int(info.get("price", -1))
    if price < 0:
        return ""
    t = load_options()["text"]
    if d.gold is not None and d.gold >= price:
        return t["shop_price"].format(price=price, gold=d.gold, left=d.gold-price)
    return t["shop_price_only"].format(price=price)


def build(rec: Any, legal: list[Any], d: DeckAssessment, limit: int = 3) -> list[str]:
    from .data_loader import load_explain_rules
    data = load_options()
    t = data["text"]
    patterns = data["patterns"]
    info = rec.label.meta["option_info"]
    effect = str(info.get("effect") or "")
    name = _name(rec)
    eff_text = sentence(clause(effect)) if effect else t["unknown_effect"].format(n=info.get("option_pos", rec.row+1))
    kind = info.get("option_kind_zh") or ""
    out = [t["recommend"].format(name=name, kind=kind, effect=eff_text)]

    details: list[str] = []
    price = price_line(rec, d)
    if price:
        details.append(price)
    cat = info.get("primary_category")
    if cat == "relic":
        details.append(t["relic_persistent"])
    elif cat == "potion":
        details.append(t["potion_use"])

    rules = load_explain_rules()
    cfg = rules.get("roles") or {}
    lack = gaps(d)
    filled = []
    for r in lack:
        trait = (data.get("role_traits") or {}).get(r)
        if trait and any(re.search(p, effect) for p in (patterns.get("traits") or {}).get(trait, [])):
            filled.append(str(cfg[r]["name"]))
    if filled:
        details.append(t["fills"].format(roles="、".join(filled)))

    if d.hp is not None and d.max_hp:
        if re.search(patterns["heal"], effect) and d.hp < d.max_hp:
            details.append(t["heal"].format(hp=d.hp, max_hp=d.max_hp))
        if re.search(patterns["damage_self"], effect):
            # 前面已经说过血量时，不再重复一遍血量。
            if re.search(patterns["heal"], effect) and d.hp < d.max_hp:
                details.append("这个选项也要承受伤害或失去生命")
            else:
                details.append(t["cost_hp"].format(hp=d.hp, max_hp=d.max_hp))
    if re.search(patterns["gold"], effect):
        details.append(t["gold"])

    if lack and effect and not filled:
        details.append(t["deck"].format(gaps="、".join(str(cfg[r]["need"]) for r in lack[:2])))
    if not details:
        details.append(t["fit_default"])
    out.append(t["context"].format(details="；".join(details)))

    others = [a for a in legal if a.row != rec.row][:limit]
    for idx, a in enumerate(others):
        if a.label is not None and (a.label.meta or {}).get("option_info") and (a.label.meta or {}).get("card_id") is None:
            desc = describe_option(a)
        else:
            from .reasons import describe
            desc = describe(a)
        out.append(t["other_prefix"] + desc)

    if others:
        a = others[0]
        ai = (a.label.meta or {}).get("option_info") or {} if a.label else {}
        p1, p2 = int(info.get("price", -1)), int(ai.get("price", -1))
        if p1 >= 0 and p2 >= 0 and p1 < p2:
            out.append(t["cheaper_compare"].format(name=name, other=others[0].label.title, diff=p2-p1))
        else:
            ae = str(ai.get("effect") or "")
            if rec is not None:
                out.append(_comparison(name, effect, a, ae, t, patterns))
    return out


def _comparison(name: str, effect: str, a: Any, ae: str, t: dict, patterns: dict) -> str:
    other = a.label.title if a.label is not None else a.short
    if re.search(patterns["damage_self"], ae) and not re.search(patterns["damage_self"], effect):
        return t["safer_compare"].format(name=name, other=other)
    if effect and ae and effect != ae:
        return t["different_compare"].format(name=name, other=other)
    return t["same_compare"].format(name=name)
