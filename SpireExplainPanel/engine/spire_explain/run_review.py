# -*- coding: utf-8 -*-
"""v6.0.0 赛后复盘：读取游戏的对局记录（history/*.run），用中文讲这局输在哪、赢在哪。

只读本地文件，不调用网络；「让 API 分析」由 ai_api.analyze_review 处理。文字都在 data/run_review.json。
"""
from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any

from .data_loader import data_dir, load_explain_rules, load_zh_monsters

_HERE = Path(__file__).resolve().parent


def _coop_dir() -> Path:
    for p in (_HERE.parent / "coop_data", _HERE.parent.parent / "coop_data"):
        if (p / "card_ratings.json").is_file():
            return p
    raise FileNotFoundError("coop_data/card_ratings.json")


def _read(p: Path) -> dict[str, Any]:
    return json.loads(p.read_text(encoding="utf-8-sig"))


class Res:
    def __init__(self) -> None:
        cd = _coop_dir()
        self.cfg = _read(data_dir() / "run_review.json")
        self.t = self.cfg["text"]
        self.th = self.cfg.get("thresholds") or {}
        rt = _read(cd / "card_ratings.json")
        self.ratings = {k: float(v) for k, v in (rt.get("ratings") or {}).items()}
        cards = _read(cd / "cards.json").get("cards") or {}
        self.cards = cards
        self.mp_only = {k for k, v in cards.items() if v.get("mp_only")}
        items = _read(cd / "items.json")
        self.potions = items.get("potions") or {}
        self.chars = items.get("characters") or {}
        self.monsters = (load_zh_monsters() or {}).get("monsters") or {}
        rules = _read(cd / "coop_rules.json")
        sc = rules.get("score") or {}
        self.coop_tiers = (float(sc.get("strength_min", 2.45)), float(sc.get("formed_min", 2.7)), float(sc.get("excellent_min", 2.95)))
        dt = load_explain_rules().get("deck_tiers") or {}
        self.solo_tiers = (float(dt.get("strength_min", 2.6)), float(dt.get("formed_min", 2.85)), float(dt.get("excellent_min", 3.1)))


_RES: Res | None = None


def res() -> Res:
    global _RES
    if _RES is None:
        _RES = Res()
    return _RES


def has_power(k: str, word: str) -> bool:
    v = res().cards.get(k) or {}
    return any(word in p for p in (v.get("powers") or []))


def key(x: Any) -> str:
    s = str(x or "")
    return s.split(".", 1)[1] if "." in s else s


def fmt(tpl: str, **kv: Any) -> str:
    out = tpl
    for k, v in kv.items():
        out = out.replace("{" + k + "}", str(v))
    return out


def card_name(k: str, r: Res) -> str:
    c = r.cards.get(k) or {}
    return str(c.get("name") or k)


def deck_score(deck: list[dict[str, Any]], r: Res) -> float | None:
    s = 0.0
    n = 0
    for c in deck:
        k = key(c.get("id"))
        if k in r.mp_only:
            continue
        if k in r.ratings:
            s += r.ratings[k]
            n += 1
    return round(s / n, 2) if n else None


def tier(score: float | None, coop: bool, r: Res) -> str:
    if score is None:
        return ""
    a, b, c = r.coop_tiers if coop else r.solo_tiers
    names = r.cfg.get("tiers") or {}
    k = "excellent" if score >= c else "formed" if score >= b else "strength" if score >= a else "unformed"
    return str(names.get(k, k))


def floors(run: dict[str, Any]) -> list[tuple[int, int, dict[str, Any]]]:
    """[(act_index, floor_number, map_point)]，层数从 1 开始累计。"""
    out = []
    f = 0
    for ai, act in enumerate(run.get("map_point_history") or []):
        for mp in act:
            f += 1
            out.append((ai, f, mp))
    return out


def stats_for(mp: dict[str, Any], pid: Any) -> dict[str, Any] | None:
    for ps in mp.get("player_stats") or []:
        if ps.get("player_id") == pid:
            return ps
    ps = mp.get("player_stats") or []
    return ps[0] if len(ps) == 1 and pid is None else None


def deck_at(player: dict[str, Any], fl: list, upto: int) -> list[dict[str, Any]]:
    """用最终卡组倒推第 upto 层结束时的卡组（近似）：去掉之后才加入的牌，加回之后删掉或变化掉的牌。"""
    pid = player.get("id")
    later_final: list[str] = []
    back: list[dict[str, Any]] = []
    for _a, f, mp in fl:
        if f <= upto:
            continue
        ps = stats_for(mp, pid) or {}
        for c in ps.get("cards_removed") or []:
            if isinstance(c, dict) and int(c.get("floor_added_to_deck") or 0) <= upto:
                back.append(c)
        for tr in ps.get("cards_transformed") or []:
            o, n = tr.get("original_card") or {}, tr.get("final_card") or {}
            if int(o.get("floor_added_to_deck") or 0) <= upto:
                back.append(o)
                later_final.append(key(n.get("id")))
    deck = []
    for c in player.get("deck") or []:
        if int(c.get("floor_added_to_deck") or 0) > upto:
            continue
        k = key(c.get("id"))
        if k in later_final:
            later_final.remove(k)
            continue
        deck.append(c)
    return deck + back


def room_name(mp: dict[str, Any], r: Res) -> str:
    rooms = mp.get("rooms") or []
    names = []
    for rm in rooms:
        for m in rm.get("monster_ids") or []:
            n = r.monsters.get(key(m)) or key(m)
            if n not in names:
                names.append(n)
    if names:
        return "、".join(names[:3])
    if rooms and rooms[-1].get("model_id"):
        return key(rooms[-1]["model_id"])
    return str(mp.get("map_point_type") or "")


def _result(run: dict[str, Any], fl: list, r: Res) -> tuple[str, int, str]:
    last = fl[-1][1] if fl else 0
    if run.get("win"):
        return "win", last, ""
    if run.get("was_abandoned"):
        return "abandon", last, ""
    killer = room_name(fl[-1][2], r) if fl else ""
    if not killer or killer in ("monster", "elite", "boss"):
        ke = key(run.get("killed_by_encounter"))
        killer = ke if ke and ke != "NONE" else key(run.get("killed_by_event")) if key(run.get("killed_by_event")) not in ("", "NONE") else r.t["unknown_killer"]
    return "loss", last, killer


def choose_me(run: dict[str, Any], me: Any) -> dict[str, Any]:
    ps = run.get("players") or []
    for p in ps:
        if me is not None and str(p.get("id")) == str(me):
            return p
    return ps[0] if ps else {}


def build_review(run: dict[str, Any], me: Any = None, names: dict[str, str] | None = None) -> dict[str, Any]:
    r = res()
    t, th = r.t, r.th
    names = names or {}
    fl = floors(run)
    players = run.get("players") or []
    coop = len(players) > 1
    mep = choose_me(run, me)
    pid = mep.get("id")
    lines: list[dict[str, str]] = []
    facts: dict[str, Any] = {}

    def add(text: str, style: str = "text") -> None:
        if text:
            lines.append({"text": text, "style": style})

    kind, last_floor, killer = _result(run, fl, r)
    facts.update(result=kind, floor=last_floor, killer=killer, ascension=run.get("ascension"), players=len(players))
    title = fmt(t["title_" + kind], floor=last_floor, killer=killer)
    chars = "、".join(r.chars.get(key(p.get("character")), key(p.get("character"))) for p in players)
    add(fmt(t["basic"], chars=chars, asc=run.get("ascension", 0), players=fmt(t["coop"], n=len(players)) if coop else t["solo"],
            minutes=int(run.get("run_time") or 0) // 60), "muted")

    # 血量走势
    add(t["sec_hp"], "heading")
    acts: dict[int, list] = {}
    for a, f, mp in fl:
        acts.setdefault(a, []).append((f, mp))
    hits = []
    low_overall = None
    prev_hp = None
    for a in sorted(acts):
        pts = [(f, stats_for(mp, pid), mp) for f, mp in acts[a]]
        pts = [x for x in pts if x[1]]
        if not pts:
            continue
        start_hp = prev_hp if prev_hp is not None else pts[0][1].get("current_hp", 0) + pts[0][1].get("damage_taken", 0)
        start_max = pts[0][1].get("max_hp", 0)
        low = min(pts, key=lambda x: x[1].get("current_hp", 0))
        add(fmt(t["hp_act"], act=a + 1, start=start_hp, max=start_max, end=pts[-1][1].get("current_hp", 0), max_end=pts[-1][1].get("max_hp", 0),
                low=low[1].get("current_hp", 0), low_floor=low[0]))
        if low_overall is None or low[1].get("current_hp", 0) < low_overall[0]:
            low_overall = (low[1].get("current_hp", 0), low[0])
        for f, ps, mp in pts:
            dmg = int(ps.get("damage_taken") or 0)
            mx = int(ps.get("max_hp") or 1)
            if dmg >= float(th.get("big_hit_ratio", 0.3)) * mx:
                hits.append((dmg, f, room_name(mp, r)))
        prev_hp = pts[-1][1].get("current_hp", 0)
    for dmg, f, room in sorted(hits, reverse=True)[: int(th.get("max_big_hits", 3))]:
        add(fmt(t["big_hit"], floor=f, room=room, dmg=dmg), "muted")
    facts["big_hits"] = [dict(floor=f, room=room, damage=d) for d, f, room in hits]

    # 卡组评分变化
    add(t["sec_deck"], "heading")
    timeline = []
    for a in sorted(acts):
        end_floor = acts[a][-1][0]
        is_last = a == max(acts)
        when = (t["deck_when_end"] if kind == "win" else t["deck_when_death"]) if is_last else fmt(t["deck_when_act"], act=a + 1)
        deck = mep.get("deck") or [] if is_last else deck_at(mep, fl, end_floor)
        sc = deck_score(deck, r)
        up = sum(1 for c in deck if int(c.get("current_upgrade_level") or 0) > 0) if is_last else None
        timeline.append(dict(when=when, score=sc, size=len(deck)))
        if sc is None:
            add(fmt(t["deck_no_score"], when=when))
        else:
            line = fmt(t["deck_point"], when=when, score=f"{sc:.2f}", tier=tier(sc, coop, r), size=len(deck), up=up if up is not None else "—")
            if up is None:
                line = line.replace("，— 张升级", "")
            add(line)
    facts["deck_timeline"] = timeline

    # 关键选牌
    add(t["sec_picks"], "heading")
    picks, skips = [], []
    for a, f, mp in fl:
        ps = stats_for(mp, pid) or {}
        ch = ps.get("card_choices") or []
        if not ch:
            continue
        taken = [c for c in ch if c.get("was_picked")]
        for c in taken:
            k = key((c.get("card") or {}).get("id"))
            rt = r.ratings.get(k)
            if rt is not None and rt >= float(th.get("key_pick_rating", 3.5)):
                picks.append((rt, f, k))
        if not taken:
            best = max(((r.ratings.get(key((c.get("card") or {}).get("id"))) or 0, key((c.get("card") or {}).get("id"))) for c in ch), default=(0, ""))
            if best[0] >= float(th.get("skip_warn_rating", 3.5)):
                skips.append((best[0], f, best[1]))
    for rt, f, k in sorted(picks, key=lambda x: (-x[0], x[1]))[: int(th.get("max_key_picks", 3))]:
        add(fmt(t["key_pick"], floor=f, card=card_name(k, r), rating=f"{rt:g}"))
    for rt, f, k in sorted(skips, key=lambda x: (-x[0], x[1]))[: int(th.get("max_skips", 2))]:
        add(fmt(t["skip_warn"], floor=f, card=card_name(k, r), rating=f"{rt:g}"), "muted")
    if not picks and not skips:
        add(t["no_picks"], "muted")
    facts["key_picks"] = [dict(floor=f, card=card_name(k, r), rating=rt) for rt, f, k in picks]
    facts["skips"] = [dict(floor=f, card=card_name(k, r), rating=rt) for rt, f, k in skips]

    # 路线
    add(t["sec_route"], "heading")
    cnt: dict[str, int] = {}
    heal = smith = 0
    for a, f, mp in fl:
        typ = str(mp.get("map_point_type") or "")
        cnt[typ] = cnt.get(typ, 0) + 1
        for ch in (stats_for(mp, pid) or {}).get("rest_site_choices") or []:
            if str(ch).upper() == "HEAL":
                heal += 1
            elif str(ch).upper() == "SMITH":
                smith += 1
    add(fmt(t["route"], elite=cnt.get("elite", 0), rest=cnt.get("rest_site", 0), heal=heal, smith=smith, shop=cnt.get("shop", 0),
            unknown=cnt.get("unknown", 0) + cnt.get("event", 0)))
    facts["route"] = dict(cnt, heal=heal, smith=smith)

    # 倒下时
    left = [key(p.get("id")) for p in mep.get("potions") or []]
    if kind == "loss":
        add(t["sec_death"], "heading")
        if left:
            add(fmt(t["potions_left"], n=len(left), names="、".join(str((r.potions.get(k) or {}).get("name") or k) for k in left)), "bad")
        else:
            add(t["potions_none"])
    facts["potions_left"] = left

    # 第三幕第二个 Boss
    boss2 = None
    if len(acts) >= 3:
        last_act = max(acts)
        bosses = [(f, mp) for f, mp in acts[last_act] if mp.get("map_point_type") == "boss"]
        if len(bosses) >= 2:
            boss2 = bosses[1]
    if boss2 is not None:
        add(t["sec_boss"], "heading")
        f2 = boss2[0]
        before = [stats_for(mp, pid) for a, f, mp in fl if f == f2 - 1]
        b = before[0] if before and before[0] else None
        died_here = kind == "loss" and last_floor == f2
        deck = mep.get("deck") or [] if (died_here or kind == "win") else deck_at(mep, fl, f2 - 1)
        sc = deck_score(deck, r)
        up = sum(1 for c in deck if int(c.get("current_upgrade_level") or 0) > 0)
        if b:
            hp, mx = int(b.get("current_hp") or 0), int(b.get("max_hp") or 1)
            add(fmt(t["boss_line"], hp=hp, max=mx, score=f"{sc:.2f}" if sc is not None else "—", up=up))
            add(t["boss_hp_low"] if hp < float(th.get("ready_hp_ratio", 0.6)) * mx else t["boss_hp_ok"], "bad" if hp < float(th.get("ready_hp_ratio", 0.6)) * mx else "good")
            facts["act3_boss2"] = dict(floor=f2, hp=hp, max_hp=mx, score=sc, upgraded=up, died=died_here, boss=room_name(boss2[1], r))
        if died_here and left:
            add(fmt(t["boss_potion"], n=len(left)), "bad")
        if kind == "win":
            add(t["boss_won"], "good")

    # v6.0 补充：构筑方向与关键转折
    dirs = build_direction(mep.get("deck") or [], r)
    add(t.get("sec_direction", "这局的构筑方向"), "heading")
    if dirs:
        add(fmt(t.get("direction_line", "从最终卡组看，比较明显的方向是：{dirs}。"),
                dirs="、".join(fmt(t.get("direction_item", "{name}（{n} 张）"), name=d, n=n) for d, n in dirs)))
    else:
        add(t.get("direction_none", "最终卡组里没有特别集中的方向，更像是按当时需要补牌。"), "muted")
    turns = turning_points(fl, pid, timeline, hits, picks, r)
    if turns:
        add(t.get("sec_turning", "关键转折"), "heading")
        for line in turns:
            add(line)
    facts["direction"] = [dict(name=d, count=n) for d, n in dirs]
    facts["turning_points"] = turns

    # 先说做得好的地方
    add(t.get("sec_good", "先说做得好的地方"), "heading")
    if kind == "win":
        add(t.get("good_win", "这局通关了，节奏整体很稳。"), "good")
    else:
        add(fmt(t.get("good_depth", "至少打到了第 {floor} 层，前面的路线没有崩。"), floor=last_floor), "good")
    if facts.get("route", {}).get("elite", 0) >= 3:
        add(fmt(t.get("good_elites", "精英战打了 {n} 场，收获不错。"), n=facts["route"].get("elite", 0)), "good")

    # 大家这一局（联机）
    if coop:
        add(t.get("sec_team", "大家这一局"), "heading")
        mate = 0
        team = []
        for p in players:
            is_me = p is mep
            if not is_me:
                mate += 1
            who = names.get(str(p.get("id"))) or (t["team_me"] if is_me else fmt(t["team_mate"], n=mate))
            sc = deck_score(p.get("deck") or [], r)
            team.append(dict(who=who, character=key(p.get("character")), size=len(p.get("deck") or []), score=sc))
            add(fmt(t["team_line"], who=who, char=r.chars.get(key(p.get("character")), key(p.get("character"))), size=len(p.get("deck") or []),
                    score=f"{sc:.2f}" if sc is not None else "—", tier=("，" + tier(sc, True, r)) if sc is not None else ""))
            kudos = t.get("kudos_default", "也在稳步补强卡组")
            deck_keys = [key(c.get("id")) for c in (p.get("deck") or [])]
            if any(has_power(k, "易伤") for k in deck_keys):
                kudos = t.get("kudos_vuln", kudos)
            elif any(has_power(k, "虚弱") for k in deck_keys):
                kudos = t.get("kudos_weak", kudos)
            elif sum(1 for c in (p.get("deck") or []) if int(c.get("current_upgrade_level") or 0) > 0) >= 5:
                kudos = t.get("kudos_upgrade", kudos)
            mate_title = t.get("title_default", "稳扎稳打的伙伴")
            if any(has_power(k, "易伤") for k in deck_keys):
                mate_title = t.get("title_vuln", "易伤小能手")
            elif any(has_power(k, "虚弱") for k in deck_keys):
                mate_title = t.get("title_weak", "虚弱守护者")
            elif sum(1 for c in (p.get("deck") or []) if int(c.get("current_upgrade_level") or 0) > 0) >= 5:
                mate_title = t.get("title_upgrade", "升级小管家")
            elif any((r.cards.get(k) or {}).get("block") for k in deck_keys):
                mate_title = t.get("title_block", "可靠的盾牌")
            add(fmt(t.get("team_title", "{who}：{title}"), who=who, title=mate_title), "good")
            add(fmt(t.get("team_kudos", "{who} 这边{kudos}"), who=who, kudos=kudos), "muted")
        facts["team"] = team

    # 下次可以试试
    add(t.get("sec_next", "下次可以试试"), "heading")
    if kind == "loss" and left:
        add(t.get("next_potion", "最后一战前再留一瓶药，关键回合会从容很多。"), "text")
    if kind != "win" and low_overall and mep:
        add(t.get("next_hp", "进 Boss 前如果血量偏低，优先回一点。"), "text")
    if coop:
        add(t.get("next_focus", "联机时先说好集火目标，少一分歧。"), "text")
    if kind == "win":
        extra = ""
        if low_overall and mep:
            mx = max(1, int((stats_for(fl[-1][2], pid) or {}).get("max_hp") or 1))
            if low_overall[0] < float(th.get("low_hp_ratio", 0.35)) * mx:
                extra = fmt(t["sum_win_extra_hp"], low=low_overall[0])
        add(fmt(t["sum_win"], extra=extra), "good")
    elif kind == "abandon":
        add(t["sum_abandon"], "muted")
    else:
        act_no = fl[-1][0] + 1 if fl else 1
        if boss2 is not None and last_floor == boss2[0]:
            add(t["sum_act3_boss2"], "bad")
        elif act_no >= 3:
            add(t["sum_act3"], "bad")
        else:
            add(fmt(t["sum_early"], act=act_no), "bad")

    return {"title": title, "lines": lines, "facts": facts, "start_time": run.get("start_time"), "coop": coop}



# v6.0 补充：构筑方向。按 card_guide.json 里每张牌的 direction 统计最终卡组的主要方向。
def build_direction(deck: list[dict[str, Any]], r: Res) -> list[tuple[str, int]]:
    guide = getattr(r, "guide", None)
    if guide is None:
        try:
            guide = (_read(_coop_dir() / "card_guide.json").get("cards") or {})
        except Exception:
            guide = {}
        r.guide = guide
    counts: dict[str, int] = {}
    basics = set()
    for group in ("strike", "defend"):
        pass
    for c in deck:
        k = key(c.get("id"))
        if k.startswith("STRIKE_") or k.startswith("DEFEND_"):
            continue
        for d in (guide.get(k) or {}).get("direction") or []:
            counts[str(d)] = counts.get(str(d), 0) + 1
    ranked = sorted(counts.items(), key=lambda x: (-x[1], x[0]))
    return [(d, n) for d, n in ranked if n >= 2][:2]


def turning_points(fl: list, pid: Any, timeline: list, hits: list, picks: list, r: Res) -> list[str]:
    t = r.t
    out: list[str] = []
    if hits:
        dmg, f, room = sorted(hits, reverse=True)[0]
        out.append(fmt(t.get("turn_big_hit", "第 {floor} 层「{room}」一场掉了 {dmg} 血，是这局掉血最多的一场。"), floor=f, room=room, dmg=dmg))
    scored = [x for x in timeline if x.get("score") is not None]
    best = None
    for a, b in zip(scored, scored[1:]):
        diff = round(b["score"] - a["score"], 2)
        if best is None or diff > best[0]:
            best = (diff, a, b)
    if best and best[0] >= float(r.th.get("turn_score_gain", 0.15)):
        out.append(fmt(t.get("turn_score_up", "从{before}到{after}，卡组评分从 {s1} 升到 {s2}，这段时间卡组提升比较明显。"),
                       before=best[1]["when"], after=best[2]["when"], s1=f"{best[1]['score']:.2f}", s2=f"{best[2]['score']:.2f}"))
    if picks:
        rt, f, k = sorted(picks, key=lambda x: (-x[0], x[1]))[0]
        out.append(fmt(t.get("turn_key_pick", "第 {floor} 层拿下「{card}」（评分 {rating}），是这局比较关键的一张牌。"), floor=f, card=card_name(k, r), rating=f"{rt:g}"))
    return out[: int(r.th.get("max_turning_points", 3))]

def review_file(path: str | Path, me: Any = None, names: dict[str, str] | None = None) -> dict[str, Any]:
    return build_review(json.loads(Path(path).read_text(encoding="utf-8-sig")), me, names)


def list_runs(directory: str | Path, limit: int = 10, result: str | None = None, mode: str | None = None, character: str | None = None) -> list[dict[str, Any]]:
    r = res()
    t = r.t
    files = sorted(Path(directory).glob("*.run"), key=lambda p: p.name, reverse=True)
    out = []
    result = (result or "all").lower()
    mode = (mode or "all").lower()
    character = (character or "all").upper()
    for p in files:
        if len(out) >= limit:
            break
        try:
            run = json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        fl = floors(run)
        kind, last, _k = _result(run, fl, r)
        n = len(run.get("players") or [])
        if result not in ("all", "", None) and kind != result:
            continue
        if mode == "solo" and n != 1:
            continue
        if mode == "coop" and n <= 1:
            continue
        if character not in ("ALL", "", "NONE") and character != "ALL":
            chars_set = {key(pl.get("character")) for pl in run.get("players") or []}
            if character not in chars_set:
                continue
        res_text = t["list_win"] if kind == "win" else t["list_abandon"] if kind == "abandon" else fmt(t["list_loss"], floor=last)
        try:
            date = datetime.datetime.fromtimestamp(int(run.get("start_time") or 0)).strftime("%m-%d %H:%M")
        except Exception:
            date = ""
        chars = "、".join(r.chars.get(key(pl.get("character")), key(pl.get("character"))) for pl in run.get("players") or [])
        out.append({"file": str(p), "text": fmt(t["list_line"], date=date, result=res_text, chars=chars, asc=run.get("ascension", 0)), "result": kind, "players": n})
    return out
