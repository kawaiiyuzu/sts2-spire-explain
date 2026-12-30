# -*- coding: utf-8 -*-
"""把模型已给出的推荐，结合卡牌效果和当前卡组讲成大白话。只解释，不改变推荐。"""

from __future__ import annotations

from typing import Any, Mapping

from .data_loader import card_type_zh, load_explain_rules, map_point_zh
from .deck_assess import DeckAssessment, gaps
from .effects import card_roles, clause, effect, effect_text, route, sentence


def meta(a: Any) -> dict[str, Any]:
    if a is None or a.label is None:
        return {}
    return a.label.meta or {}


def is_card(a: Any) -> bool:
    return meta(a).get("card_id") is not None


def is_skip(a: Any) -> bool:
    if a is None or a.label is None:
        return False
    v3 = load_explain_rules().get("explain_v3") or {}
    return a.label.verb == "SKIP" or meta(a).get("option_id") in (v3.get("skip_keys") or [])


def is_reroll(a: Any) -> bool:
    v3 = load_explain_rules().get("explain_v3") or {}
    return a is not None and meta(a).get("option_id") in (v3.get("reroll_keys") or [])


def name(a: Any) -> str:
    if a is None:
        return ""
    if is_card(a):
        return f"「{a.label.title}」"
    if is_skip(a):
        return "「跳过」"
    short = str(a.short or "")
    # 「选择「万花筒」」本身已有书名号，外面不再套一层。
    if "「" in short:
        return short
    return f"「{short}」"


def roles_of(a: Any) -> list[str]:
    m = meta(a)
    return card_roles(m.get("card_key"), m.get("card_type"))


def cost_of(a: Any) -> int | None:
    m = meta(a)
    if m.get("costs_x"):
        return None
    c = m.get("cost")
    if c is None:
        c = effect(m.get("card_key")).get("cost")
    try:
        return int(c) if c is not None else None
    except (TypeError, ValueError):
        return None


def cost_text(a: Any) -> str:
    if meta(a).get("costs_x"):
        return "X费"
    c = cost_of(a)
    if c is None:
        return ""
    if c < 0:
        return "不能打出"
    return f"{c}费"


def attrs(a: Any) -> str:
    m = meta(a)
    bits = []
    if m.get("card_type"):
        bits.append(card_type_zh(str(m["card_type"])) + "牌")
    c = cost_text(a)
    if c:
        bits.append(c)
    return "，".join(bits)


def describe(a: Any, frame: Any = None, resources: Any = None) -> str:
    """一个动作本身带来什么。"""
    if a is None:
        return ""
    rules = load_explain_rules()
    v3 = rules.get("explain_v3") or {}
    m = meta(a)
    if is_card(a):
        t = effect_text(m.get("card_key"), int(m.get("upgrade") or 0))
        at = attrs(a)
        head = name(a) + (f"（{at}）" if at else "")
        target_bit = ""
        if m.get("target_creature_row") is not None and frame is not None:
            try:
                from .combat_facts import read_combat, target_phrase
                facts = read_combat(frame, resources)
                phrase = target_phrase(facts.get("enemies") or [], int(m["target_creature_row"]))
                if not phrase:
                    phrase = str(m.get("target_monster_zh") or "")
                if phrase:
                    target_bit = f"，目标是{phrase}"
            except Exception:
                if m.get("target_monster_zh"):
                    target_bit = f"，目标是{m['target_monster_zh']}"
        if t:
            return f"{head}{target_bit}：{sentence(clause(t))}"
        kw = effect(m.get("card_key")).get("keywords") or []
        if kw:
            return f"{head}{target_bit}：{'、'.join(map(str, kw))}。"
        return f"{head}{target_bit}：暂时没有收录这张牌的效果说明。"
    from . import option_reasons
    if option_reasons.applies(a):
        return option_reasons.describe_option(a)
    if m.get("potion_key"):
        from .options import potion_description
        pt = potion_description(str(m["potion_key"]))
        if pt:
            return f"「{a.short}」：{sentence(clause(pt))}"
    if is_skip(a):
        return "「跳过」：这次不拿新牌，保持现在的卡组。"
    if is_reroll(a):
        return "「重掷」：放弃现在这几张牌，换一组新的卡牌奖励。"
    if m.get("point_type"):
        rt = route(m.get("point_type"))
        return f"「{map_point_zh(str(m['point_type']))}」：{rt.get('effect') or '进入这个地图节点。'}"
    oe = (v3.get("option_effects") or {}).get(m.get("option_id"))
    if oe:
        return f"「{a.short}」：{oe}"
    ve = (v3.get("verb_effects") or {}).get(a.label.verb if a.label else "")
    if ve:
        return f"「{a.short}」：{ve}"
    return f"「{a.short}」。"


def role_names(rs: list[str]) -> str:
    cfg = load_explain_rules().get("roles") or {}
    return "、".join(str(cfg[r]["name"]) for r in rs if r in cfg)


def _rating(a: Any) -> float | None:
    r = meta(a).get("removal_rating")
    try:
        return float(r) if r is not None else None
    except (TypeError, ValueError):
        return None


def fit(a: Any, d: DeckAssessment) -> str:
    """这张牌和当前卡组的关系。"""
    rules = load_explain_rules()
    cfg = rules.get("roles") or {}
    v3 = rules.get("explain_v3") or {}
    m = meta(a)
    rs = roles_of(a)
    if d.total <= 0:
        return ""
    lack = gaps(d)
    parts: list[str] = []
    filled = [r for r in lack if r in rs]
    others = [r for r in rs if r not in filled]

    if filled:
        facts = []
        for r in filled[:2]:
            n = d.roles.get(r, 0)
            non = d.nonbasic_roles.get(r, 0)
            if r in (v3.get("non_basic_focus_roles") or []) and n > 0:
                facts.append(f"现有 {n} 张{cfg[r]['short'].replace('过牌牌', '能过牌的牌')}，其中非基础牌 {non} 张")
            elif n == 0:
                facts.append(f"现在还没有能提供{cfg[r]['name']}的牌")
            else:
                facts.append(f"能提供{cfg[r]['name']}的牌只有 {n} 张")
        benefits = [str(cfg[r]["benefit"]) for r in filled[:2]]
        parts.append(
            f"它补的是{role_names(filled[:2])}："
            + "，".join(facts)
            + "。"
            + "，".join(benefits)
            + "。"
        )
        if others:
            parts.append("另外它还能提供" + role_names(others) + "，一张牌能兼顾几种用途。")
    elif rs:
        counts = "，".join(f"{cfg[r]['name']} {d.roles.get(r, 0)} 张" for r in rs[:3] if r in cfg)
        parts.append(f"它能加强你已有的{role_names(rs[:3])}（当前卡组里提供这些效果的牌：{counts}），让这类打法更容易打出来。")
    else:
        parts.append("它提供的是上面几类之外的特殊效果，可以从它的牌面文字看它适合什么场合。")

    key = m.get("card_key")
    dup = d.card_counts.get(key, 0) if key else 0
    if dup:
        parts.append(f"卡组里已经有 {dup} 张同名牌。")

    c = cost_of(a)
    if c is not None and 0 <= c <= int(v3.get("low_cost", 1)) and d.high_cost > 0:
        parts.append(f"卡组里有 {d.high_cost} 张高费牌，这张 {c} 费牌比较容易和它们在同一回合打出。")
    elif c is not None and c >= int(v3.get("high_cost", 3)):
        parts.append(f"它需要 {c} 费，打出时通常要占掉这一回合的大部分能量。")

    from .effects import unremovable_keyword
    eternal = unremovable_keyword(m.get("card_key"))
    if eternal:
        parts.append(str((rules.get("unremovable") or {})["added"]).format(keyword=eternal))
    rt = _rating(a)
    if rt is not None and d.avg_removal_rating is not None:
        avg = d.avg_removal_rating
        if rt > avg:
            parts.append(f"这张牌评分 {rt:g}，比卡组平均的 {avg:g} 高，比较值得留，加进来能让整体更好一些。")
        elif rt < avg:
            parts.append(f"这张牌评分 {rt:g}，比卡组平均的 {avg:g} 低；评分只是通用参考，没考虑你现在的卡组。")
    if d.basics and d.basics / d.total >= float(v3.get("basics_high_ratio", 0.5)) and not m.get("is_basic"):
        after = d.basics / (d.total + 1)
        parts.append(f"现在基础牌占 {d.basics}/{d.total} 张，加入这张非基础牌后会降到 {d.basics}/{d.total + 1} 张（{after:.0%}）。")
    if d.eternal_average_note and (eternal or rt is not None):
        parts.append(d.eternal_average_note)
    return "".join(parts)


def pair_compare(rec: Any, alt: Any, d: DeckAssessment) -> str:
    """推荐牌和另一张牌的具体差别。"""
    if not is_card(rec) or not is_card(alt):
        return ""
    rr, ar = roles_of(rec), roles_of(alt)
    lack = gaps(d)
    diffs: list[str] = []
    only_rec = [r for r in rr if r not in ar]
    only_alt = [r for r in ar if r not in rr]
    if only_rec:
        useful = [r for r in only_rec if r in lack]
        s = f"{name(rec)}能提供{role_names(only_rec)}，{name(alt)}没有这些效果"
        if useful:
            s += "，而这正是当前卡组比较缺的方面"
        diffs.append(s)
    shared = [r for r in rr if r in ar]
    upgraded = any(int(meta(x).get("upgrade") or 0) > 0 for x in (rec, alt))
    if not upgraded:
        er, ea = effect(meta(rec).get("card_key")), effect(meta(alt).get("card_key"))
        for r, f, unit in (("block", "block", "点格挡"), ("damage", "damage", "点伤害"), ("draw", "draw", "张抽牌")):
            if r in shared:
                x, y = float(er.get(f) or 0), float(ea.get(f) or 0)
                if f == "damage" and (er.get("hit_count") or ea.get("hit_count")):
                    continue
                if x > y > 0:
                    diffs.append(f"在{role_names([r])}上，{name(rec)}能提供 {x:g}{unit}，比{name(alt)}的 {y:g}{unit}更多")
    cr, ca = cost_of(rec), cost_of(alt)
    if cr is not None and ca is not None and 0 <= cr < ca:
        diffs.append(f"{name(rec)}只需要 {cr} 费，比{name(alt)}的 {ca} 费更容易打出")
    r1, r2 = _rating(rec), _rating(alt)
    if r1 is not None and r2 is not None and r1 > r2:
        diffs.append(f"{name(rec)}的评分是 {r1:g}，也比{name(alt)}的 {r2:g} 高，更值得留")
    if diffs:
        text = "；".join(diffs) + "。"
        return f"和{name(alt)}相比，" + text
    common = role_names(shared)
    if common:
        return f"和{name(alt)}相比，两张牌都有{common}的效果，具体数值可以看上面的牌面效果；推荐拿的还是{name(rec)}。"
    return f"{name(alt)}走的是另一个方向，两张牌的效果没有直接重合；推荐拿的还是{name(rec)}。"


def card_reward(rec: Any, legal: list[Any], d: DeckAssessment) -> list[str]:
    rules = load_explain_rules()
    v3 = rules.get("explain_v3") or {}
    limit = int(v3.get("max_alternatives", 3))
    out: list[str] = []
    offered = [a for a in legal if is_card(a)]

    if is_card(rec):
        out.append("推荐拿" + describe(rec))
        f = fit(rec, d)
        if f:
            out.append("放进你现在的卡组：" + f)
        alts = [a for a in offered if a.row != rec.row][:limit]
        for a in alts:
            out.append("没选的" + describe(a))
        if alts:
            out.append(pair_compare(rec, alts[0], d))
            for a in alts[1:]:
                t = pair_compare(rec, a, d)
                if t:
                    out.append(t)
        skip = next((a for a in legal if is_skip(a)), None)
        if skip is not None and d.total > 0:
            rt = _rating(rec)
            if rt is not None and d.avg_removal_rating is not None and rt > d.avg_removal_rating:
                out.append(f"跳过可以让卡组保持 {d.total} 张，但会错过{name(rec)}；这张牌评分 {rt:g}，高于卡组平均的 {d.avg_removal_rating:g}，值得留下，加进来能让之后抽到的牌更好一些。")
            else:
                out.append(f"跳过会让卡组保持 {d.total} 张；拿{name(rec)}则会给卡组加上这张牌的效果，这次推荐的是拿牌。")
        return [x for x in out if x]

    # 跳过或重掷
    if is_skip(rec):
        if d.total > 0:
            out.append(f"这次跳过，卡组会保持 {d.total} 张不变。不加入新牌，现有的关键牌被抽到的机会就不会被稀释。")
        else:
            out.append("这次跳过，不把任何一张提供的牌加入卡组。")
    elif is_reroll(rec):
        out.append("这次重掷会放弃当前这几张牌，换一组新的奖励，有机会拿到更适合现在卡组的牌。")

    for a in offered[: limit + 1]:
        m = meta(a)
        line = "没拿的" + describe(a)
        notes: list[str] = []
        rs = roles_of(a)
        lack = [r for r in gaps(d) if r in rs]
        rt = _rating(a)
        if m.get("is_basic"):
            notes.append("它是基础牌")
        dup = d.card_counts.get(m.get("card_key"), 0)
        if dup:
            notes.append(f"卡组里已有 {dup} 张同名牌")
        from .effects import unremovable_keyword
        eternal = unremovable_keyword(m.get("card_key"))
        if rt is not None and eternal:
            notes.append(str((rules.get("unremovable") or {})["offered"]).format(rating=rt, keyword=eternal))
        elif rt is not None and d.avg_removal_rating is not None:
            if rt <= float(v3.get("rating_weak_max", 2)):
                notes.append(f"评分 {rt:g}，本身不太值得留")
            elif rt < d.avg_removal_rating:
                notes.append(f"评分 {rt:g}，比卡组平均的 {d.avg_removal_rating:g} 低一些")
            else:
                notes.append(f"评分 {rt:g}，和卡组平均的 {d.avg_removal_rating:g} 差不多")
        if rs:
            if lack:
                if m.get("is_basic"):
                    notes.append("它提供的" + role_names(lack[:2]) + "只是基础水平，提升有限")
                else:
                    notes.append("它能提供当前较少的" + role_names(lack))
            else:
                notes.append("它提供的" + role_names(rs[:2]) + "在当前卡组里已有对应的牌")
        elif m.get("card_key") and effect(m.get("card_key")):
            pass
        c = cost_of(a)
        if c is not None and c >= int(v3.get("high_cost", 3)):
            notes.append(f"打出需要 {c} 费")
        if notes:
            line += "从卡组对照看，" + "；".join(notes) + "。"
        out.append(line)

    if offered and is_skip(rec) and d.eternal_average_note:
        out.append(d.eternal_average_note)
    if offered and is_skip(rec):
        rated = [(_rating(a), a) for a in offered if _rating(a) is not None]
        if rated and len(rated) == len(offered) and d.avg_removal_rating is not None and max(x[0] for x in rated) <= d.avg_removal_rating:
            best_r, best = max(rated, key=lambda x: x[0])
            out.append(f"这几张里评分最高的是{name(best)}（{best_r:g}），也没有超过卡组平均的 {d.avg_removal_rating:g}，所以先不拿，能保住现在卡组的质量。")
        else:
            missing = gaps(d)
            cfg0 = rules.get("roles") or {}
            uncovered = [r for r in missing if not any(r in roles_of(a) for a in offered)]
            if missing and missing[0] in uncovered:
                out.append(f"你的当前卡组最明显的缺口在{cfg0[missing[0]]['name']}，这次提供的牌都没能补上这一点。跳过可以让现在的卡组保持紧凑，之后遇到更合适的牌再加入。")
            elif d.total >= int(v3.get("medium_deck_min", 20)):
                out.append(f"这些牌里虽然也有用处，但你已经有 {d.total} 张牌，再加牌会让原有的核心牌更难抽到；跳过能保留它们被抽到的机会。")
            else:
                out.append("跳过的好处是保留现在卡组的抽牌节奏，不因为加入一张新牌而降低原有卡牌被抽到的机会。")
    return out


def _hp_ratio(d: DeckAssessment) -> float | None:
    if d.hp is None or not d.max_hp or d.max_hp <= 0:
        return None
    return d.hp / d.max_hp


def next_nodes(frame: Any, a: Any, resources: Any) -> list[str]:
    try:
        from spire.schema import MapEdgeCol, MapNodeCol, Table  # type: ignore

        edges = frame.table(int(Table.MAP_EDGES))
        nodes = frame.table(int(Table.MAP_NODES))
        if edges is None or nodes is None:
            return []
        src = int(meta(a).get("src_row", -1))
        out: list[str] = []
        for e in edges:
            if int(e[int(MapEdgeCol.FROM_NODE_ROW)]) == src:
                j = int(e[int(MapEdgeCol.TO_NODE_ROW)])
                if 0 <= j < len(nodes):
                    label = resources.map_point_label(int(nodes[j][int(MapNodeCol.POINT_TYPE)]))
                    if label not in out:
                        out.append(label)
        return out
    except Exception:
        return []


def route_fit(pt: str, d: DeckAssessment) -> str:
    rules = load_explain_rules()
    sit = rules.get("situation") or {}
    cfg = rules.get("roles") or {}
    rt = route(pt)
    traits = rt.get("traits") or []
    hp = _hp_ratio(d)
    parts: list[str] = []

    if "hard" in traits:
        if hp is not None and hp >= float(sit.get("hp_high_ratio", 0.7)):
            parts.append(f"你现在有 {d.hp}/{d.max_hp} 点血量，血量比较充足，承受这场较难战斗的本钱更多")
        elif hp is not None and hp > float(sit.get("hp_low_ratio", 0.4)):
            parts.append(f"你现在有 {d.hp}/{d.max_hp} 点血量，还留有一部分血量应对战斗")
        elif hp is not None:
            parts.append(f"你现在有 {d.hp}/{d.max_hp} 点血量，这场战斗需要谨慎操作，但打赢后能拿到长期收益")
        if d.strong_cards:
            parts.append("卡组里已有" + "、".join(d.strong_cards[:2]) + "可以用来打这场仗")
            lack = gaps(d)
            cfg = (rules.get("roles") or {})
            if lack:
                parts.append("卡组目前在" + "、".join(str(cfg[r]["name"]) for r in lack[:2]) + "方面偏少，赢下精英拿到遗物，有机会用长期效果补强卡组")
        elif d.total > 0:
            parts.append(f"现有卡组有 {d.roles.get('damage', 0)} 张能造成伤害的牌、{d.roles.get('block', 0)} 张能提供格挡的牌")
    elif "fight" in traits:
        if d.total > 0:
            parts.append(f"普通战斗的强度通常低于精英，你现在有 {d.roles.get('damage', 0)} 张输出牌可以打")
    elif "rest" in traits:
        if hp is not None and (d.max_hp or 0) > (d.hp or 0):
            parts.append(f"你现在 {d.hp}/{d.max_hp}，缺了 {(d.max_hp or 0) - (d.hp or 0)} 点血，可以在这里回血；如果血量够用，也可以升级卡牌")
        else:
            parts.append("你可以把这次营地用来升级卡牌")
        if d.total > d.upgraded:
            parts.append(f"卡组里还有 {d.total - d.upgraded} 张牌没有升级")
    elif "shop" in traits:
        if d.gold is not None:
            parts.append(f"你现在有 {d.gold} 金币，可以在这里花掉")
        if d.weak_cards:
            parts.append("商店的删牌功能可以处理" + d.weak_cards[0] + "这类评分较低的牌")
    elif "uncertain" in traits:
        if hp is not None and hp < float(sit.get("hp_high_ratio", 0.7)):
            parts.append(f"你现在有 {d.hp}/{d.max_hp} 点血量，问号不一定会打精英那样的硬仗，可以降低立刻硬碰硬的可能")
        else:
            parts.append("问号可能带来不同类型的收获")
        lack = gaps(d)
        if lack and d.total > 0:
            parts.append("卡组还可以补" + "、".join(str(cfg[r]["need"]) for r in lack[:2]) + "，不过问号不保证正好给出这些")
    return ("；".join(parts) + "。") if parts else ""



def _persona():
    from .persona import get_local_persona
    return get_local_persona()


def map_choice_index(legal: list, action) -> tuple[int, int]:
    """按地图列从左到右编号，返回 (1-based index, total)。读不到列时用动作出现顺序。"""
    rows = []
    for a in legal:
        if not meta(a).get("point_type"):
            continue
        col = meta(a).get("map_col")
        try:
            col_v = int(col) if col is not None else 10_000 + a.row
        except Exception:
            col_v = 10_000 + a.row
        rows.append((col_v, a.row, a))
    rows.sort(key=lambda x: (x[0], x[1]))
    total = len(rows)
    for i, (_c, _r, a) in enumerate(rows, 1):
        if a.row == action.row:
            return i, total
    return 1, max(1, total)


def room_phrase(action, legal: list) -> str:
    """带左右序号的房间说法。"""
    from .persona import fmt
    p = _persona()
    pt = str(meta(action).get("point_type") or "")
    room = map_point_zh(pt) if pt else action.short
    index, total = map_choice_index(legal, action)
    # 同类房间或总数>1时都带序号，避免分不清
    types = [str(meta(a).get("point_type") or "") for a in legal if meta(a).get("point_type")]
    same = types.count(pt) >= 2 if pt else False
    if total <= 1:
        return room
    if same or total >= 2:
        return fmt(p.get("same_type_rooms") if same else p.get("room_with_index"), index=index, room=room)
    return room


def _intent_sentence(enemy: dict) -> str:
    bits = []
    for it in enemy.get("intents") or []:
        zh = it.get("type_zh") or it.get("type") or "意图"
        dmg = it.get("damage")
        hits = it.get("hits")
        if dmg is not None:
            if hits and hits > 1:
                bits.append(f"{zh}（{dmg}点×{hits}次，合计约{dmg * hits}点）")
            else:
                bits.append(f"{zh}（{dmg}点）")
        else:
            bits.append(str(zh))
    return "、".join(bits)


def combat_reasons(frame, rec, legal, d: DeckAssessment, resources) -> list[str]:
    """战斗内讲解：只用读到的血量/意图数字；不改推荐。"""
    from .combat_facts import enemy_label, numbered_label, read_combat
    from .persona import fmt

    p = _persona()
    facts = read_combat(frame, resources)
    out: list[str] = []
    prefix = str(p.get("combat_prefix") or "")
    enemies = facts.get("enemies") or []

    # 怪物血量与意图
    if enemies:
        parts = []
        for i, e in enumerate(enemies, 1):
            label = numbered_label(enemies, e, i, len(enemies))
            hp = e.get("hp")
            max_hp = e.get("max_hp")
            block = e.get("block")
            from .persona import fmt
            if hp is not None and max_hp is not None:
                chunk = fmt(p.get("combat_hp_line") or "{name}还剩 {hp}/{max_hp} 血", name=label, hp=hp, max_hp=max_hp)
            elif hp is not None:
                chunk = f"{label}还剩 {hp} 血"
            else:
                chunk = label
            if block:
                chunk += f"，身上还有 {block} 点格挡"
            intent = _intent_sentence(e)
            if intent:
                chunk += "，" + fmt(p.get("combat_intent_line") or "这回合像是要{intent}", intent=intent)
            parts.append(chunk)
        out.append((prefix + "；".join(parts) + "。") if prefix else ("；".join(parts) + "。"))
    elif facts.get("in_combat"):
        out.append(prefix + str(p.get("missing_combat") or "这会儿还没看到怪物的血量和意图，先说说这一步本身。"))

    # 玩家血量
    player = facts.get("player") or {}
    if player.get("hp") is not None and player.get("max_hp"):
        pb = player.get("block")
        line = f"你现在 {player['hp']}/{player['max_hp']}"
        if pb:
            line += f"，格挡 {pb}"
        out.append(line + "。")

    # 高伤害提醒：只陈述事实 + 解释官方为何仍选该动作，绝不改推荐
    total_incoming = 0
    any_dmg = False
    for e in enemies:
        if e.get("intent_damage_total") is not None:
            any_dmg = True
            total_incoming += int(e["intent_damage_total"])
    player_block = int(player.get("block") or 0)
    high = any_dmg and total_incoming >= max(8, player_block + 5)

    desc = describe(rec, frame, resources)
    head = str(p.get("recommend_prefix") or "推荐") + desc
    out.append(head)

    roles = roles_of(rec) if is_card(rec) else []
    is_blockish = "block" in roles or (rec.label and "防御" in (rec.short or ""))
    is_attackish = "damage" in roles or (rec.label and rec.label.verb == "PLAY_CARD" and "攻击" in (rec.short or ""))

    if high:
        note = str(p.get("high_damage_note") or "")
        if is_blockish or (rec.label and rec.label.verb == "END_TURN" and player_block >= total_incoming):
            out.append(note + str(p.get("block_focus") or ""))
        elif is_attackish:
            # 说明伤害高但官方仍选进攻
            kill_hint = ""
            if is_card(rec) and enemies:
                # 不编造能击杀，除非有明确低血且推荐是进攻——只说「官方仍选进攻」
                low = [e for e in enemies if e.get("hp") is not None and int(e["hp"]) <= 12]
                if low:
                    kill_hint = f"{numbered_label(enemies, low[0], 1, len(enemies))}血量已经不高，"
            out.append(note + kill_hint + str(p.get("attack_focus") or ""))
        else:
            out.append(note + str(p.get("other_focus") or "不过这步还是按推荐来就好。"))
    else:
        if roles:
            cfg = load_explain_rules().get("roles") or {}
            out.append("这张牌提供" + role_names(roles) + "，" + "，".join(str(cfg[r]["benefit"]) for r in roles[:2] if r in cfg) + "。")

    # 结束回合
    if rec.label and rec.label.verb == "END_TURN":
        if any_dmg and player_block >= total_incoming:
            out.append(f"你现在有 {player_block} 点格挡，挡得住这回合约 {total_incoming} 点伤害，按推荐结束回合就好。")
        elif any_dmg:
            out.append(f"这回合对面大约要打你 {total_incoming} 点，推荐的是直接结束回合，就这样收尾吧。")

    # 少量对比
    limit = int((load_explain_rules().get("explain_v3") or {}).get("max_alternatives", 3))
    for a in [x for x in legal if x.row != rec.row][: min(2, limit)]:
        out.append("没选的" + describe(a, frame, resources))
    return [x for x in out if x]



def map_reasons(frame: Any, rec: Any, legal: list[Any], d: DeckAssessment, resources: Any) -> list[str]:
    if not meta(rec).get("point_type"):
        return generic(rec, legal, d)
    out: list[str] = []
    pt = str(meta(rec)["point_type"])
    rt = route(pt)
    p = _persona()
    room = room_phrase(rec, legal)
    first = str(p.get("map_prefix") or "走") + room + "：" + str(rt.get("effect") or "")
    if rt.get("benefit"):
        first += str(rt["benefit"]) + "。" if pt != "Unknown" else ""
    out.append(first)
    f = route_fit(pt, d)
    if f:
        lead = str(p.get("map_fit_lead") or "")
        out.append((lead + f) if lead else f)

    nx = next_nodes(frame, rec, resources)
    if nx:
        line = "接下来能去" + "或".join(nx) + "。"
        from .data_loader import load_zh_labels
        zh_map = load_zh_labels().get("map_point") or {}
        notes = (load_explain_rules().get("explain_v3") or {}).get("next_node_notes") or {}
        for key, note in notes.items():
            if zh_map.get(key) in nx:
                line += note + "。"
                break
        out.append(line)

    seen_rows = {rec.row}
    limit = int((load_explain_rules().get("explain_v3") or {}).get("max_alternatives", 3))
    count = 0
    for a in legal:
        if a.row in seen_rows:
            continue
        apt = meta(a).get("point_type")
        if not apt:
            continue
        seen_rows.add(a.row)
        apt = str(apt)
        art = route(apt)
        an = room_phrase(a, legal)
        # 推荐的房间在第一条已经写过位置，这里只写房间名，不再重复「从左往右第几个」。
        pn = map_point_zh(pt) if pt else rec.short
        at, pt_tr = art.get("traits") or [], rt.get("traits") or []
        line = str(p.get("alt_lead") or "另一边是") + f"{an}：" + str(art.get("effect") or "")
        if "relic" in pt_tr and "relic" not in at:
            line += f"{pn}能更确定地拿到遗物"
            if "uncertain" in at:
                line += "，这边的结果则不完全确定"
            line += "。"
        elif "rest" in pt_tr and ("fight" in at):
            line += f"选{pn}可以先恢复或强化现有卡组，不用马上再打一场。"
        elif "shop" in pt_tr:
            line += f"选{pn}能直接决定金币花在哪里，而这边给什么没有这么可控。"
        elif ("hard" in at) and "hard" not in pt_tr:
            line += f"这边要面对更强的敌人；走{pn}可以避开这一步的硬仗，把血量留给后面。"
        elif "shop" in pt_tr:
            pass
        out.append(line)
        count += 1
        if count >= limit:
            break
    return out


def generic(rec: Any, legal: list[Any], d: DeckAssessment) -> list[str]:
    from . import option_reasons
    if option_reasons.applies(rec):
        limit = int((load_explain_rules().get("explain_v3") or {}).get("max_alternatives", 3))
        return option_reasons.build(rec, legal, d, limit)
    out = [str(_persona().get("recommend_prefix") or "推荐") + describe(rec)]
    price = option_reasons.price_line(rec, d)
    if price:
        out.append(price + "。")
    if is_card(rec):
        rs = roles_of(rec)
        if rs:
            cfg = load_explain_rules().get("roles") or {}
            out.append("这张牌提供" + role_names(rs) + "，" + "，".join(str(cfg[r]["benefit"]) for r in rs[:2] if r in cfg) + "。")
    elif meta(rec).get("option_id") == "REST_OPTION:HEAL" and d.hp is not None and d.max_hp:
        out.append(f"你现在的血量是 {d.hp}/{d.max_hp}，还缺 {max(0, d.max_hp - d.hp)} 点，回复生命能让你更稳地应付后面的战斗。")
    limit = int((load_explain_rules().get("explain_v3") or {}).get("max_alternatives", 3))
    for a in [x for x in legal if x.row != rec.row][:limit]:
        out.append("没选的" + describe(a))
    return out



def _kind_sub(frame: Any) -> int:
    try:
        from spire.schema import G  # type: ignore
        return int(frame.gvals[int(G.KIND_SUB)])
    except Exception:
        return 0


def card_select_reasons(frame: Any, rec: Any, legal: list[Any], d: DeckAssessment) -> list[str]:
    """选牌操作：说明这次是删除、升级还是其他选择，并补上其他候选牌的效果。"""
    cfg = load_explain_rules().get("card_select_presets") or {}
    sub = str(_kind_sub(frame))
    lead = str((cfg.get("subs") or {}).get(sub) or cfg.get("fallback") or "这次是在选择一张牌。")
    out = [lead]
    verb = rec.label.verb if rec is not None and rec.label is not None else ""
    if verb in ("CONFIRM_SELECTION", "CANCEL") or not is_card(rec):
        out.append(describe(rec))
        limit = int((load_explain_rules().get("explain_v3") or {}).get("max_alternatives", 3))
        for a in [x for x in legal if x.row != rec.row][:limit]:
            out.append(str(cfg.get("other_prefix") or "另一个选项是") + describe(a))
        return [x for x in out if x]

    out.append(describe(rec))
    from .effects import unremovable_keyword
    eternal = unremovable_keyword(meta(rec).get("card_key"))
    removal = sub == "10"
    if removal and eternal:
        out.append(str(cfg.get("removal_eternal") or "{name}带{keyword}，无法删除。").format(
            name=name(rec), keyword=eternal
        ))
    elif removal:
        rt = _rating(rec)
        avg = d.avg_removal_rating
        if rt is not None and avg is not None:
            out.append(str(cfg.get("removal_rating") or "{name}的评分是 {rating:g}，卡组平均评分是 {avg:g}。").format(
                name=name(rec), rating=rt, avg=avg
            ))
            if rt < avg - 1e-9:
                out.append(str(cfg.get("removal_low") or ""))
            elif rt > avg + 1e-9:
                out.append(str(cfg.get("removal_high") or ""))
            else:
                out.append(str(cfg.get("removal_same") or ""))
    elif sub in ("6", "7"):
        note = str(cfg.get("upgrade_note") or "")
        if note:
            out.append(note)
    else:
        rs = roles_of(rec)
        if rs:
            roles = load_explain_rules().get("roles") or {}
            out.append("这张牌提供" + role_names(rs) + "，" + "，".join(str(roles[r]["benefit"]) for r in rs[:2] if r in roles) + "。")

    limit = int((load_explain_rules().get("explain_v3") or {}).get("max_alternatives", 3))
    prefix = str(cfg.get("other_prefix") or "另一个选项是")
    for a in [x for x in legal if x.row != rec.row][:limit]:
        line = prefix + describe(a)
        if removal:
            ek = unremovable_keyword(meta(a).get("card_key"))
            if ek:
                line += str(cfg.get("removal_eternal") or "{name}带{keyword}，无法删除。").format(name=name(a), keyword=ek)
        out.append(line)
    return [x for x in out if x]


def build_reasons(frame: Any, kind: str, rec: Any, legal: list[Any], d: DeckAssessment, resources: Any) -> list[str]:
    from . import option_reasons
    if kind == "COMBAT":
        return combat_reasons(frame, rec, legal, d, resources)
    if kind in ("EVENT", "REST", "REWARD", "SHOP", "TREASURE", "BUNDLE", "CONFIRM") and option_reasons.applies(rec):
        return generic(rec, legal, d)
    is_reward = kind == "CARD_REWARD" or any(a.label and a.label.verb == "PICK_OFFER_CARD" for a in legal)
    if kind == "MAP":
        return map_reasons(frame, rec, legal, d, resources)
    if kind == "CARD_SELECT":
        return card_select_reasons(frame, rec, legal, d)
    if is_reward and (is_card(rec) or is_skip(rec) or is_reroll(rec)):
        return card_reward(rec, legal, d)
    return generic(rec, legal, d)
