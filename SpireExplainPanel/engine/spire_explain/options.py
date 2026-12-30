# -*- coding: utf-8 -*-
"""解析事件、遗物、商店、营地等选项。名称、效果和说明文字来自 data/zh_options.json。"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Any

from . import data_loader
from .data_loader import data_dir
from .effects import clause, effect_text, sentence


@lru_cache(maxsize=1)
def load_options() -> dict[str, Any]:
    p = data_dir() / "zh_options.json"
    if not p.is_file():
        return {}
    return json.loads(p.read_text(encoding="utf-8-sig"))


def _table(frame: Any, tid: int):
    try:
        return frame.table(int(tid))
    except Exception:
        return None


def _row(frame: Any, tid: int, idx: int):
    t = _table(frame, tid)
    if t is None or idx < 0 or idx >= len(t):
        return None
    return t[idx]


def _key(resources: Any, cat: str, idx: int) -> str:
    try:
        k = str(resources.vocab.name(cat, int(idx)))
        return "" if k in ("", "<PAD>", "<UNK>") else k
    except Exception:
        return ""


def _item(category: str, key: str, resources: Any, idx: int = -1, upgrade: int = 0) -> dict[str, Any]:
    from .data_loader import card_zh_name
    if category == "card":
        n = card_zh_name(key) if key else None
        if n and upgrade:
            n = f"{n}+{upgrade}" if upgrade > 1 else n + "+"
        return {"category": category, "key": key, "name": n or "", "text": effect_text(key, upgrade) if key else ""}
    e = (load_options().get(category) or {}).get(key) or {}
    return {"category": category, "key": key, "name": str(e.get("name") or ""), "text": str(e.get("text") or ""), "rarity": str(e.get("rarity") or "")}


def _entity(frame: Any, table: int, row: int, resources: Any) -> dict[str, Any] | None:
    from spire import schema as S
    r = _row(frame, table, row)
    if r is None:
        return None
    if table == int(S.Table.CARDS):
        idx = int(r[int(S.CardCol.CARD_ID)])
        return _item("card", _key(resources, "card", idx), resources, idx, int(r[int(S.CardCol.UPGRADE_LEVEL)]))
    if table == int(S.Table.RELICS):
        return _item("relic", _key(resources, "relic", int(r[int(S.RelicCol.RELIC_ID)])), resources)
    if table == int(S.Table.POTIONS):
        return _item("potion", _key(resources, "potion", int(r[int(S.PotionCol.POTION_ID)])), resources)
    return None


def resolve(frame: Any, src: int, resources: Any, okind: str, key_name: str) -> dict[str, Any]:
    from spire import schema as S
    data = load_options()
    text = data.get("text") or {}
    opts = _table(frame, int(S.Table.OPTIONS))
    o = opts[src]
    oid = f"{okind}:{key_name}"
    pos = int(o[int(S.OptionCol.POS)])
    n = pos + 1 if pos >= 0 else src + 1

    items: list[dict[str, Any]] = []
    direct = _entity(frame, int(o[int(S.OptionCol.REF_TABLE)]), int(o[int(S.OptionCol.REF_ROW)]), resources)
    if direct:
        items.append(direct)

    refs = _table(frame, int(S.Table.REFS))
    if refs is not None:
        off = int(o[int(S.OptionCol.REF_OFF)])
        cnt = int(o[int(S.OptionCol.REF_CNT)])
        candidates = list(range(off, off + cnt)) if off >= 0 and cnt > 0 else []
        if not candidates:
            candidates = [
                i for i in range(len(refs))
                if int(refs[i][int(S.RefCol.OWNER_TABLE)]) == int(S.Table.OPTIONS)
                and int(refs[i][int(S.RefCol.OWNER_ROW)]) == src
            ]
        for i in candidates:
            if i < 0 or i >= len(refs):
                continue
            ref = refs[i]
            it = _entity(frame, int(ref[int(S.RefCol.ENT_TABLE)]), int(ref[int(S.RefCol.ENT_ROW)]), resources)
            if it is None:
                try:
                    cat = S.RefCategory(int(ref[int(S.RefCol.CATEGORY)])).name.lower()
                except Exception:
                    continue
                if cat == "unknown":
                    continue
                it = _item(cat, _key(resources, cat, int(ref[int(S.RefCol.VOCAB_ID)])), resources)
            if not any(x["category"] == it["category"] and x["key"] == it["key"] and x["name"] == it["name"] for x in items):
                items.append(it)

    variables: dict[str, int] = {}
    vs = _table(frame, int(S.Table.VARS))
    if vs is not None:
        for v in vs:
            if int(v[int(S.VarCol.OWNER_TABLE)]) == int(S.Table.OPTIONS) and int(v[int(S.VarCol.OWNER_ROW)]) == src:
                vn = _key(resources, "var_name", int(v[int(S.VarCol.VAR_ID)]))
                if vn:
                    variables[vn] = int(v[int(S.VarCol.SHOWN)])

    entry: dict[str, Any] = {}
    if okind == "EVENT_OPTION":
        entry = dict((data.get("event") or {}).get(key_name) or {})
    generic = dict((data.get("options") or {}).get(oid) or {})
    if not entry:
        entry = generic

    zh = data_loader.load_zh_labels().get("option") or {}
    title = str(zh.get(oid) or entry.get("name") or "")
    effect = str(entry.get("text") or "")
    template = str(entry.get("template") or "")
    if template:
        effect, missing = _render_template(template, variables)
        if missing and entry.get("text"):
            effect = str(entry.get("text") or effect)

    named = [x for x in items if x.get("name")]
    primary = None
    kind_name = str((data.get("fallbacks") or {}).get("kind_names", {}).get(okind) or "")
    if okind == "BUNDLE" and named:
        cards = "、".join(f"「{x['name']}」" for x in named)
        title = text["bundle"].format(n=n, cards=cards)
        effect = " ".join(f"「{x['name']}」：{sentence(clause(x['text']))}" for x in named if x.get("text"))
        if not effect:
            effect = text["bundle_effect"].format(cards=cards)
    else:
        if direct and direct.get("name"):
            primary = direct
        elif key_name in (data.get("relic_option_keys") or []) or okind == "TREASURE_RELIC" or not title:
            primary = next((x for x in named if x["category"] == "relic"), None)
            if primary is None and not title:
                primary = named[0] if named else None
        if primary is None and not title:
            # 某些选项可能直接用物品编号作为键
            for cat in ("relic", "potion"):
                e = (data.get(cat) or {}).get(key_name)
                if e:
                    primary = _item(cat, key_name, resources)
                    break
        if primary is not None:
            title = primary["name"]
            item_text = primary.get("text") or ""
            if entry.get("event") and key_name not in (data.get("relic_option_keys") or []) and entry.get("text"):
                # 事件本身有独立名称和效果时保留事件选项名
                title = str(entry["name"])
            else:
                effect = item_text or effect
            if not any(x is primary for x in items) and primary not in items:
                items.insert(0, primary)

    fallback_reason = ""
    if not title or not re.search(r"[\u4e00-\u9fff]", title):
        fb = data.get("fallbacks") or {}
        reasons = fb.get("reasons") or {}
        if not key_name or key_name in ("0", "<PAD>", "<UNK>", "-1") or key_name.isdigit() or key_name in (data.get("relic_option_keys") or []):
            fallback_reason = str(reasons.get("no_id") or "")
        else:
            fallback_reason = str(reasons.get("no_translation") or "").format(name=kind_name)
        title = str(fb.get("specific") or "").format(n=n)

    price = int(o[int(S.OptionCol.PRICE)])
    amount = int(o[int(S.OptionCol.AMOUNT)])
    if oid == "REWARD_ITEM:Gold" and amount >= 0:
        effect = text["amount_gold"].format(amount=amount)

    related = []
    for x in named:
        if primary is not None and x == primary:
            continue
        if okind == "BUNDLE":
            continue
        s = f"「{x['name']}」"
        if x.get("text"):
            if x["text"] not in effect:
                s += "（" + clause(x["text"]) + "）"
        related.append(s)
    if related:
        effect = (sentence(clause(effect)) if effect else "") + text["related"].format(items="；".join(related[:3]))

    price_note = ""
    if okind == "SHOP_ENTRY" and price >= 0:
        price_note = text["shop_price_only"].format(price=price)
    short_fmt = text["buy"] if okind == "SHOP_ENTRY" and oid != "SHOP_ENTRY:CARD_REMOVAL" else text["choose"]
    if okind in (data_loader.load_zh_labels().get("option_direct") or []) and not fallback_reason:
        short = title
    else:
        short = short_fmt.format(name=title)
    if price_note:
        short += f"（{price}金币）"

    display_kind = kind_name
    if primary is not None and primary["category"] in ("relic", "potion"):
        lookup = data.get("category_names") or {}
        display_kind = str(lookup.get(primary["category"]) or display_kind)
        if primary.get("rarity"):
            display_kind = primary["rarity"] if primary["rarity"].endswith(display_kind) else display_kind + "·" + primary["rarity"]
    if entry.get("event") and primary is None:
        display_kind = f"{entry['event']}·{kind_name}"
    elif entry.get("event") and primary is not None:
        display_kind = f"{entry['event']}·{display_kind}"

    if fallback_reason:
        effect = str((data.get("fallbacks") or {}).get("fallback_detail") or "").format(reason=fallback_reason).strip("（）") + "。" + effect

    return {
        "title": title,
        "short": short,
        "effect": effect,
        "option_kind_zh": display_kind,
        "option_pos": n,
        "price": price,
        "amount": amount,
        "items": items,
        "primary_category": primary["category"] if primary else "",
        "fallback_reason": fallback_reason,
    }


def _render_template(template: str, variables: dict[str, int]) -> tuple[str, bool]:
    # 游戏文本中的条件表达式：目前仅休息处的少量描述使用简化文本。
    data = load_options()
    for raw, replacement in (data.get("template_fallbacks") or {}).items():
        if template == raw:
            template = replacement
    missing = False
    def sub(m: re.Match) -> str:
        nonlocal missing
        k = m.group(1).split(":")[0].strip()
        if k in variables:
            return str(variables[k])
        defaults = data.get("variable_defaults") or {}
        if k in defaults:
            return str(defaults.get(k) or "")
        missing = True
        return ""
    out = re.sub(r"\{([^{}]*)\}", sub, template)
    out = out.replace("（）", "")
    return out.strip(), missing


def potion_description(key: str) -> str:
    return str(((load_options().get("potion") or {}).get(key) or {}).get("text") or "")
