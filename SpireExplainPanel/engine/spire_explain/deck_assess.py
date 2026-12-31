# -*- coding: utf-8 -*-
"""根据当前 frame 里的牌库信息整理实时卡组评估（不是模型自然语言）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .data_loader import card_type_zh, load_explain_rules
from .effects import card_roles, effect, unremovable_keyword
from .labels import LabelResources

try:
    from spire.schema import CardCol, SeatCol, Table, Zone  # type: ignore
except Exception:  # pragma: no cover
    CardCol = SeatCol = Table = Zone = None  # type: ignore


@dataclass
class DeckAssessment:
    total: int = 0
    by_type: dict[str, int] = field(default_factory=dict)
    upgraded: int = 0
    curses: int = 0
    statuses: int = 0
    basics: int = 0
    avg_removal_rating: float | None = None
    weak_cards: list[str] = field(default_factory=list)
    eternal_cards: list[str] = field(default_factory=list)
    eternal_average_note: str = ""
    removable_avg_rating: float | None = None
    strong_cards: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    hp: int | None = None
    max_hp: int | None = None
    gold: int | None = None
    floor: int | None = None
    roles: dict[str, int] = field(default_factory=dict)
    nonbasic_roles: dict[str, int] = field(default_factory=dict)
    card_counts: dict[str, int] = field(default_factory=dict)
    high_cost: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "by_type": dict(self.by_type),
            "upgraded": self.upgraded,
            "curses": self.curses,
            "statuses": self.statuses,
            "basics": self.basics,
            "avg_removal_rating": self.avg_removal_rating,
            "weak_cards": list(self.weak_cards),
            "eternal_cards": list(self.eternal_cards),
            "eternal_average_note": self.eternal_average_note,
            "removable_avg_rating": self.removable_avg_rating,
            "strong_cards": list(self.strong_cards),
            "notes": list(self.notes),
            "hp": self.hp,
            "max_hp": self.max_hp,
            "gold": self.gold,
            "floor": self.floor,
            "roles": dict(self.roles),
            "nonbasic_roles": dict(self.nonbasic_roles),
            "high_cost": self.high_cost,
        }


def _tbl(frame: Any, tid: int):
    try:
        return frame.table(tid)
    except Exception:
        return None


def assess_deck(frame: Any, resources: LabelResources) -> DeckAssessment:
    """从 CARDS 表汇总当前构筑快照，并结合 removal-ratings 标出偏弱/偏强牌。"""
    out = DeckAssessment()
    rules = load_explain_rules().get("deck_assess", {})
    weak_max = float(rules.get("weak_rating_max", 3))
    strong_min = float(rules.get("strong_rating_min", 6))
    list_limit = int(rules.get("list_limit", 5))
    thick_min = int(rules.get("thick_deck_min", 35))
    basics_cfg = rules.get("basics_ratio_or_count") or {}
    basics_ratio = float(basics_cfg.get("ratio", 0.333))
    basics_min = int(basics_cfg.get("min_count", 6))
    min_comp = int(rules.get("min_deck_for_composition_notes", 12))

    if Table is None or CardCol is None or Zone is None:
        out.notes.append("暂时无法读取卡组数据。")
        return out

    cards = _tbl(frame, int(Table.CARDS))
    seats = _tbl(frame, int(Table.SEATS))
    seat = 0
    try:
        from spire.schema import G as _G  # type: ignore

        seat = int(frame.gvals[int(_G.ACTING_SEAT)])
    except Exception:
        seat = 0
    if seats is None or not (0 <= seat < len(seats)):
        seat = 0
    if seats is not None and len(seats) > 0:
        s0 = seats[seat]
        try:
            out.hp = int(s0[int(SeatCol.HP)])
            out.max_hp = int(s0[int(SeatCol.MAX_HP)])
            out.gold = int(s0[int(SeatCol.GOLD)])
        except Exception:
            pass
    try:
        from spire.schema import G  # type: ignore

        out.floor = int(frame.gvals[int(G.TOTAL_FLOOR)])
    except Exception:
        pass

    if cards is None or len(cards) == 0:
        out.notes.append("当前帧没有可读的牌数据。")
        return out

    deck_rows = []
    combat_rows = []
    for i in range(len(cards)):
        z = int(cards[i][int(CardCol.ZONE)])
        if seats is not None and len(seats) > 1 and int(cards[i][int(CardCol.SEAT)]) != seat:
            continue  # v5.9.6：联机时只看本机玩家自己的牌
        if z == int(Zone.DECK):
            deck_rows.append(i)
        elif z in (int(Zone.HAND), int(Zone.DRAW), int(Zone.DISCARD), int(Zone.EXHAUST), int(Zone.PLAY)):
            combat_rows.append(i)

    rows = deck_rows if deck_rows else combat_rows
    if not rows:
        rows = [
            i
            for i in range(len(cards))
            if int(cards[i][int(CardCol.ZONE)]) not in (0, int(Zone.OFFER), int(Zone.PREVIEW))
        ]
        if not rows:
            out.notes.append("未找到牌库或手牌区牌面。")
            return out
        out.notes.append("本帧没有独立 DECK 区，评估用的是当前可见牌堆合计（可能含战斗中分区）。")
    elif not deck_rows:
        out.notes.append("战斗中：把手牌、抽牌堆和弃牌堆里的牌合在一起看。")

    rated: list[tuple[float, str, int]] = []
    eternal_rated: list[tuple[float, int]] = []
    removable: dict[tuple[float, str], int] = {}
    removal_cfg = load_explain_rules().get("unremovable") or {}
    all_rules = load_explain_rules()
    role_cfg = all_rules.get("roles") or {}
    v3 = all_rules.get("explain_v3") or {}
    role_counts = {k: 0 for k in role_cfg}
    nonbasic = {k: 0 for k in role_cfg}
    type_counts: dict[str, int] = {}
    total = upgraded = curses = statuses = basics = 0

    for i in rows:
        crow = cards[i]
        count = max(1, int(crow[int(CardCol.COUNT)]))
        cid = int(crow[int(CardCol.CARD_ID)])
        up = int(crow[int(CardCol.UPGRADE_LEVEL)])
        key = resources.card_key(cid)
        title = resources.card_title(cid, up)
        ctype = resources.card_type(cid, up) or "None"
        type_counts[ctype] = type_counts.get(ctype, 0) + count
        total += count
        if up > 0:
            upgraded += count
        if ctype == "Curse":
            curses += count
        if ctype == "Status":
            statuses += count
        rec = None
        if resources.catalog is not None:
            try:
                rec = resources.catalog.entry("card", cid, up)
            except Exception:
                rec = None
        if rec and rec.get("is_basic_strike_or_defend"):
            basics += count
        is_basic = bool(rec and rec.get("is_basic_strike_or_defend"))
        out.card_counts[key] = out.card_counts.get(key, 0) + count
        for role in card_roles(key, ctype):
            role_counts[role] = role_counts.get(role, 0) + count
            if not is_basic:
                nonbasic[role] = nonbasic.get(role, 0) + count
        cost = (rec or {}).get("energy_cost", effect(key).get("cost"))
        try:
            if cost is not None and int(cost) >= int(v3.get("high_cost", 3)):
                out.high_cost += count
        except (TypeError, ValueError):
            pass
        eternal = unremovable_keyword(key)
        if resources.removal_ratings and key in resources.removal_ratings:
            rating_value = float(resources.removal_ratings[key])
            rated.append((rating_value, title, count))
            if eternal:
                eternal_rated.append((rating_value, count))
            else:
                removable[(rating_value, title)] = removable.get((rating_value, title), 0) + count
        if eternal:
            note = str(removal_cfg["card_note"]).format(name=title, keyword=eternal)
            if note not in out.eternal_cards:
                out.eternal_cards.append(note)

    out.total = total
    out.by_type = {
        card_type_zh(k): v for k, v in sorted(type_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    }
    out.upgraded = upgraded
    out.curses = curses
    out.statuses = statuses
    out.basics = basics
    out.roles = role_counts
    out.nonbasic_roles = nonbasic

    if rated:
        merged: dict[tuple[float, str], int] = {}
        for r, title, c in rated:
            merged[(r, title)] = merged.get((r, title), 0) + c
        rated = [(r, title, c) for (r, title), c in merged.items()]
        s = sum(r * c for r, _, c in rated)
        n = sum(c for _, _, c in rated)
        out.avg_removal_rating = round(s / max(1, n), 2)
        rated_sorted = sorted(rated, key=lambda t: (t[0], t[1]))
        if eternal_rated:
            es = sum(r * c for r, c in eternal_rated)
            en = sum(c for _, c in eternal_rated)
            kw = "、".join(str(k) for k in removal_cfg.get("keywords") or [])
            if n > en:
                other = (s - es) / (n - en)
                out.removable_avg_rating = round(other, 2)
                if s / n < other - 1e-9:
                    out.eternal_average_note = str(removal_cfg["average_lowered"]).format(
                        keyword=kw, avg=out.avg_removal_rating, other=out.removable_avg_rating)
            else:
                out.eternal_average_note = str(removal_cfg["only_eternal_rated"]).format(keyword=kw)
        weak = []
        for (r, title), c in sorted(removable.items(), key=lambda t: t[0]):
            if "暂时没有中文名" in title or "未收录中文名" in title:
                continue
            if r <= weak_max:
                weak.append(f"{title}（评分 {r:g}）" + (f"×{c}" if c > 1 else ""))
            if len(weak) >= list_limit:
                break
        strong = []
        for r, title, c in sorted(rated, key=lambda t: (-t[0], t[1])):
            if "暂时没有中文名" in title or "未收录中文名" in title:
                continue
            if r >= strong_min:
                strong.append(f"{title}（评分 {r:g}）" + (f"×{c}" if c > 1 else ""))
            if len(strong) >= list_limit:
                break
        out.weak_cards = weak
        out.strong_cards = strong

    if total > 0:
        out.notes.extend(_plain_notes(out, all_rules, thick_min, basics_ratio, basics_min))
    return out


def gaps(d: DeckAssessment) -> list[str]:
    """按卡组构成找出相对缺少的方面，缺得越多越靠前。阈值来自数据文件。"""
    rules = load_explain_rules()
    role_cfg = rules.get("roles") or {}
    v3 = rules.get("explain_v3") or {}
    if d.total <= 0:
        return []
    scored: list[tuple[float, str]] = []
    focus = v3.get("non_basic_focus_roles") or []
    basics_share = d.basics / d.total
    for name, cfg in role_cfg.items():
        low = float(cfg.get("low_share", 0))
        n = d.roles.get(name, 0)
        if low <= 0:
            continue
        if name in focus:
            extra = d.nonbasic_roles.get(name, 0)
            insufficient = n / d.total < low
            basic_only = basics_share >= float(v3.get("basics_high_ratio", 0.5)) and extra < int(v3.get("few_nonbasic_max", 2))
            if insufficient or basic_only:
                deficit = 1.0 - min(1.0, (n / d.total) / low)
                if extra == 0:
                    deficit += 0.5
                scored.append((deficit, name))
        elif n / d.total < low:
            scored.append((1.0 - (n / d.total) / low, name))
    scored.sort(key=lambda x: -x[0])
    return [name for _, name in scored]


def _plain_notes(d: DeckAssessment, rules: dict, thick_min: int, basics_ratio: float, basics_min: int) -> list[str]:
    role_cfg = rules.get("roles") or {}
    v3 = rules.get("explain_v3") or {}
    focus = v3.get("non_basic_focus_roles") or []
    total = d.total
    out: list[str] = []

    strengths: list[str] = []
    for name, cfg in role_cfg.items():
        n = d.roles.get(name, 0)
        if n <= 0:
            continue
        effective = d.nonbasic_roles.get(name, 0) if name in focus else n
        if effective > 0 and name not in gaps(d) and n / total >= float(cfg.get("good_share", 1)):
            strengths.append(f"{cfg['strong']}（{n} 张）")
    if d.strong_cards:
        strengths.append("评分较高、值得保留的牌有" + "、".join(d.strong_cards[:3]))
    if strengths:
        out.append("优势方面：" + "；".join(strengths) + "。")
    else:
        out.append("优势方面：目前还没有特别突出的方面，卡组主要由基础牌和普通牌组成。")

    weaknesses: list[str] = []
    lack = gaps(d)
    for name in lack:
        cfg = role_cfg[name]
        n = d.roles.get(name, 0)
        if name in focus and n > d.nonbasic_roles.get(name, 0):
            extra = d.nonbasic_roles.get(name, 0)
            if extra == 0:
                weaknesses.append(f"{cfg['name']}目前只靠 {n} 张基础牌")
            else:
                weaknesses.append(f"{cfg['name']}方面共 {n} 张，其中非基础牌只有 {extra} 张")
        else:
            weaknesses.append(f"{cfg['low']}（现有 {n} 张）")
    basics_high = d.basics >= max(basics_min, int(total * basics_ratio))
    if basics_high:
        weaknesses.append(f"基础打击和防御有 {d.basics} 张，占 {d.basics / total:.0%}，会占掉不少抽牌")
    dead = d.curses + d.statuses
    if dead:
        weaknesses.append(f"还有 {dead} 张诅咒或状态牌，抽到时会浪费手牌位置")
    if total >= thick_min:
        weaknesses.append(f"卡组已有 {total} 张，找关键牌需要更多回合")
    if weaknesses:
        out.append("不足之处：" + "；".join(weaknesses) + "。")
    else:
        out.append("不足之处：从现有牌的效果看，没有特别明显的缺口。")

    needs = [str(role_cfg[n]["need"]) for n in lack[:2]]
    tail = ""
    if d.weak_cards and (basics_high or dead):
        tail = "如果之后有删牌机会，可以优先删掉" + d.weak_cards[0]
    if needs:
        line = "可以留意" + "、".join(needs)
        line += ("；" + tail + "。") if tail else "。"
    elif tail:
        line = "不用急着加牌，遇到评分明显高于现有牌的再考虑；" + tail + "。"
    else:
        line = "可以继续找能和现有牌配合、评分更高的牌。"
    if d.eternal_cards and not d.weak_cards and (basics_high or dead):
        out_cfg = rules.get("unremovable") or {}
        line += str(out_cfg.get("only_unremovable") or "")
    out.append("后续补充：" + line)
    # v5.8：卡组评估不再单独列出「无法删除」；永恒牌不能删是常识，也不要建议删除它们。

    summary = rules.get("deck_summary") or {}
    detail = "、".join(f"{cfg['name']} {d.roles.get(name, 0)} 张" for name, cfg in role_cfg.items())
    rating = ""
    if d.avg_removal_rating is not None:
        rating = str(summary.get("overview_rating") or "，平均评分 {avg:g}（评分越高越值得保留）").format(avg=d.avg_removal_rating)
    overview = str(summary.get("overview") or "当前卡组共 {total} 张，其中已升级 {upgraded} 张{rating}。").format(
        total=total, upgraded=d.upgraded, rating=rating
    )
    if d.basics:
        overview += str(summary.get("overview_basics") or "基础牌有 {basics} 张。").format(basics=d.basics)
    overview += f"按效果来看，{detail}（一张牌可能同时算进几类）。"
    if d.eternal_average_note:
        overview += d.eternal_average_note
    out.insert(0, "整体情况：" + overview)
    if d.avg_removal_rating is not None:
        extra = str(summary.get("next_rating") or "之后优先考虑评分高于当前平均 {avg:g} 的牌。").format(avg=d.avg_removal_rating)
        for i, note in enumerate(out):
            if note.startswith("后续补充："):
                if extra not in note:
                    out[i] = note.rstrip("。") + "。" + extra
                break
    return out


def score_tier(avg: float | None) -> dict[str, str] | None:
    """v5.9.8：单人卡组评分四档。门槛和文字都在 explain_rules.json 的 deck_tiers 里。"""
    if avg is None:
        return None
    cfg = load_explain_rules().get("deck_tiers") or {}
    a = float(avg)
    if a >= float(cfg.get("excellent_min", 3.1)):
        key = "excellent"
    elif a >= float(cfg.get("formed_min", 2.85)):
        key = "formed"
    elif a >= float(cfg.get("strength_min", 2.6)):
        key = "strength"
    else:
        key = "unformed"
    styles = cfg.get("styles") or {}
    text = str(cfg.get(key) or "")
    line = str(cfg.get("line") or "卡组评分 {avg} / 5，{text}").format(avg=f"{a:.2f}", text=text)
    return {"key": key, "style": str(styles.get(key) or "text"), "text": line}
