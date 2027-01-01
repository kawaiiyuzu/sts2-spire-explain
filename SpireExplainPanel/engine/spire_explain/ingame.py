# -*- coding: utf-8 -*-
"""把已有讲解整理成游戏内面板用的简短内容；不改变推荐。"""
from __future__ import annotations

import json
import re
from typing import Any

from .data_loader import data_dir

_cache: tuple[int, dict[str, Any]] | None = None


def load_panel_config() -> dict[str, Any]:
    global _cache
    p = data_dir() / "ingame_panel.json"
    installed = data_dir().parents[2] / "ingame_panel.json"
    if data_dir().parents[2].name == "SpireExplainPanel" and installed.is_file():
        p = installed
    stamp = p.stat().st_mtime_ns
    if _cache is None or _cache[0] != stamp:
        _cache = (stamp, json.loads(p.read_text(encoding="utf-8-sig")))
    return _cache[1]


def _match(text: str, patterns: list[str]) -> bool:
    return any(re.search(p, text) for p in patterns)


def shorten(text: str, limit: int) -> str:
    """优先在完整句或分句处截断。"""
    text = text.replace("**", "").strip()
    if limit <= 0 or len(text) <= limit:
        return text
    cut = text[:limit]
    for marks in ("。！？", "；"):
        pos = max(cut.rfind(m) for m in marks)
        if pos >= limit // 3:
            return cut[:pos] + "。"
    pos = cut.rfind("，")
    if pos >= limit // 3:
        return cut[:pos] + "……"
    # 避免截断英文单词或卡名括号
    cut = cut[: max(1, limit - 1)]
    if cut.rfind("「") > cut.rfind("」"):
        cut = cut[: cut.rfind("「")]
    return cut.rstrip("，；、： ") + "……"


# 动作短名开头可能自带的动词；模板结尾已经有同一个动词时去掉，避免「选择选择」「选择拿牌」。
_ACTION_VERBS = ("选择选项", "确认选择", "选择牌", "选择", "拿牌", "购买", "打出", "前往")


def smooth_action(action: str, template: str) -> str:
    """按模板里 {action} 前面的字，去掉动作短名开头重复的动词。"""
    action = str(action or "").strip()
    before = str(template or "").split("{action}", 1)[0].rstrip()
    if before.endswith("选择"):
        for verb in ("拿牌", "打出", "购买", "使用药水", "丢弃药水"):
            if action.startswith(verb + "「"):
                action = action[len(verb):]
                break
    for verb in _ACTION_VERBS:
        if action.startswith(verb) and before.endswith(verb):
            rest = action[len(verb):]
            if rest:
                action = rest
            break
    return action


def dedupe_verbs(text: str) -> str:
    """显示前去掉叠在一起的动词：「选择选择」→「选择」，「选择拿牌」→「选择」。"""
    text = str(text or "")
    text = text.replace("，是是更优", "，「是」是更优")
    for _ in range(3):
        new = re.sub(r"选择\s*选择", "选择", text)
        new = re.sub(r"选择\s*(?:拿牌|打出|购买)(?=\s*「)", "选择", new)
        if new == text:
            break
        text = new
    return text


def model_data_wording(text: Any) -> str:
    """玩家看到的文字里，把「官方推荐 / 官方 AI / 官方结果」这类称呼换成「模型数据」。

    「官方 SpireAdvisor」这类产品名不在面板讲解文字里改。
    """
    t = str(text or "")
    if "官方" not in t:
        return t
    for old, new in (
        ("推荐仍是官方的", "推荐仍按模型数据"),
        ("官方 AI 推荐", "模型数据的推荐"),
        ("官方AI推荐", "模型数据的推荐"),
        ("官方 AI", "模型数据"),
        ("官方AI", "模型数据"),
        ("官方推荐", "模型数据"),
        ("官方结果", "模型数据"),
        ("官方的结果", "模型数据"),
        ("官方最终给出的结果", "模型数据最终给出的结果"),
    ):
        t = t.replace(old, new)
    # 其余「官方更看好」「官方让先防」等说法
    t = re.sub(r"官方(?!\s*SpireAdvisor)", "模型数据", t)
    return t


def _deck_score(deck: Any) -> dict[str, str] | None:
    """v5.9.8：单人卡组评估顶部的评分档位（两位小数，带颜色）。"""
    if deck is None or getattr(deck, "total", 0) <= 0:
        return None
    from .deck_assess import score_tier
    tier = score_tier(getattr(deck, "avg_removal_rating", None))
    if tier is None:
        return None
    return {"key": tier["key"], "style": tier["style"], "text": tier["text"]}


def _score_lines(exp: Any) -> list[str]:
    """每张可选卡牌的评分，以及拿了之后卡组平均评分是升还是降。本地预设特色，API 不改写。"""
    from . import reasons

    kind = str(getattr(exp, "kind", "") or "")
    if kind == "COMBAT":
        return []
    deck = getattr(exp, "deck", None)
    if deck is None:
        return []
    avg = getattr(deck, "avg_removal_rating", None)
    lines: list[str] = []
    seen: set[int] = set()
    for a in getattr(exp, "ranked", []) or []:
        if getattr(a, "banned", False) or a.row in seen:
            continue
        if not reasons.is_card(a):
            continue
        seen.add(a.row)
        rt = reasons._rating(a)
        title = reasons.name(a)
        if rt is None:
            lines.append(f"{title}：暂时没有评分。")
            continue
        if avg is None:
            lines.append(f"{title}：评分 {rt:g}。")
            continue
        if rt > avg + 1e-9:
            trend = "升"
        elif rt < avg - 1e-9:
            trend = "降"
        else:
            trend = "不变"
        from .data_loader import load_explain_rules
        presets = load_explain_rules().get("score_line_presets") or {}
        sub = int(getattr(exp, "kind_sub", 0) or 0)
        from .effects import unremovable_keyword
        eternal = unremovable_keyword(reasons.meta(a).get("card_key"))
        if kind == "CARD_SELECT" and sub == 10 and eternal:
            lines.append(str(presets.get("remove_eternal") or "{title}：评分 {rating:g}；这张牌带{keyword}，无法删除。").format(
                title=title, rating=rt, keyword=eternal
            ))
            continue
        if kind == "CARD_SELECT" and sub == 10:
            # 删除时，去掉低于平均的牌会让平均评分上升。
            if trend == "降":
                key, word = "remove_up", "升"
            elif trend == "升":
                key, word = "remove_down", "降"
            else:
                key, word = "remove_same", "不变"
            lines.append(str(presets.get(key) or "").format(title=title, rating=rt, avg=avg, trend=word))
            continue
        if kind == "CARD_SELECT":
            lines.append(str(presets.get("select") or "{title}：评分 {rating:g}，卡组平均 {avg:g}。").format(
                title=title, rating=rt, avg=avg
            ))
            continue
        if trend == "不变":
            lines.append(str(presets.get("take_same") or f"{title}：评分 {rt:g}，卡组平均 {avg:g}；拿了之后平均评分基本不变。").format(
                title=title, rating=rt, avg=avg
            ))
        else:
            key = "take_up" if trend == "升" else "take_down"
            lines.append(str(presets.get(key) or f"{title}：评分 {rt:g}，卡组平均 {avg:g}；拿了之后平均评分会{trend}。").format(
                title=title, rating=rt, avg=avg, trend=trend
            ))
    return lines


def _reword_panel(panel: dict[str, Any]) -> dict[str, Any]:
    out = dict(panel)
    for key in ("recommendation", "why_title", "deck_title", "disclaimer", "chat_reply", "chat_user"):
        if isinstance(out.get(key), str):
            out[key] = model_data_wording(out[key])
    if isinstance(out.get("why"), list):
        out["why"] = [model_data_wording(x) if isinstance(x, str) else x for x in out["why"]]
    if isinstance(out.get("api_thoughts"), list):
        out["api_thoughts"] = [model_data_wording(x) if isinstance(x, str) else x for x in out["api_thoughts"]]
    if isinstance(out.get("preset_scores"), list):
        out["preset_scores"] = [model_data_wording(x) if isinstance(x, str) else x for x in out["preset_scores"]]
    deck = []
    for s in out.get("deck") or []:
        if isinstance(s, dict):
            s = dict(s)
            if isinstance(s.get("text"), str):
                s["text"] = model_data_wording(s["text"])
            if isinstance(s.get("title"), str):
                s["title"] = model_data_wording(s["title"])
        deck.append(s)
    if "deck" in out:
        out["deck"] = deck
    return out


def build_panel(exp: Any) -> dict[str, Any]:
    from . import reasons

    cfg = load_panel_config()
    t = cfg["text"]
    lim = cfg["limits"]
    sel = cfg["selection"]
    rec = exp.recommended
    lines: list[str] = []
    for raw in exp.why_lines:
        if not raw or raw == exp.disclaimer or _match(raw, sel["exclude"]) or _match(raw, sel["drop"]):
            continue
        line = raw
        for pattern, replacement in sel["replacements"]:
            line = re.sub(pattern, replacement, line)
        line = line.replace("旁边还有选择「", "旁边还有「")
        lines.append(line)

    primary: list[tuple[int, str]] = []
    secondary: list[tuple[int, str]] = []
    counts = [0] * len(sel["groups"])
    for i, line in enumerate(lines):
        dropped = False
        for j, group in enumerate(sel["groups"]):
            if _match(line, group["patterns"]):
                counts[j] += 1
                dropped = counts[j] > int(group["max"])
                break
        if dropped:
            secondary.append((i, line))
        elif _match(line, sel["secondary"]):
            secondary.append((i, line))
        else:
            primary.append((i, line))

    maximum = int(lim["max_reasons"])
    chosen = primary[:maximum]
    # 有路线对比等内容被列为次要时，给第一条次要内容留位置
    if len(primary) >= maximum:
        alternatives = [x for x in secondary if _match(x[1], sel.get("prefer_secondary", ["^另一条路"]))]
        if alternatives:
            chosen = primary[: maximum - 1] + alternatives[:1]
    preferred = sel.get("prefer_secondary", [])
    secondary.sort(key=lambda x: (not _match(x[1], preferred), x[0]))
    for item in secondary:
        if len(chosen) >= maximum:
            break
        if item not in chosen:
            chosen.append(item)
    chosen.sort(key=lambda x: x[0])
    result = [shorten(x[1], int(lim["reason_chars"])) for x in chosen]

    if rec is not None:
        others = [a for a in exp.ranked if a.row != rec.row and not a.banned]
        try:
            from .persona import get_local_persona, fmt
            persona = get_local_persona()
        except Exception:
            persona = {}
        if others:
            second = others[0]
            second_name = reasons.name(second)
            # 「旁边还有选择「万花筒」」里的「选择」是多余的。
            if second_name.startswith("选择「"):
                second_name = second_name[len("选择"):]
            tmpl = str(persona.get("prob_line") or t["model_data_second"])
            model_line = fmt(
                tmpl,
                prob=f"{rec.prob:.1%}",
                second=second_name,
                second_prob=f"{second.prob:.1%}",
            )
        else:
            tmpl = str(persona.get("prob_line_solo") or t["model_data"])
            model_line = fmt(tmpl, prob=f"{rec.prob:.1%}")
        if len(result) < int(lim["min_reasons"]):
            result.append(model_line)
        rec_tmpl = str(persona.get("rec_line") or t["recommendation"])
        # 「选择拿牌「放松+」比较稳。」里「选择」和「拿牌」叠在一起，去掉中间的「拿牌」。
        action_text = smooth_action(str(rec.short or ""), rec_tmpl)
        # 「模型数据显示，选择「涅奥的护符」…」里的「选择」是多余的，去掉。
        if action_text.startswith("选择「"):
            action_text = action_text[len("选择"):]
        if "{action}" in rec_tmpl:
            recommendation = fmt(rec_tmpl, action=action_text, prob=f"{rec.prob:.1%}")
        else:
            recommendation = t["recommendation"].format(action=action_text, prob=f"{rec.prob:.1%}")
        recommendation = dedupe_verbs(recommendation)
    else:
        recommendation = t["no_recommendation"]

    deck = exp.deck
    notes = list(deck.notes) if deck is not None else []
    sections = []
    for key, prefix in cfg["deck_prefixes"].items():
        value = next((n[len(prefix):] for n in notes if n.startswith(prefix)), None)
        if value is None:
            value = next((n for n in notes), t["unknown"]) if key == "strength" else t["unknown"]
        sections.append({"key": key, "title": t[key], "text": shorten(value, int(lim["deck_chars"]))})

    minimum = int(lim["min_reasons"])
    if len(result) < minimum:
        for line in exp.compare_lines:
            clean = line.rsplit("（概率 ", 1)[0]
            text = t["alternative"].format(option=clean)
            if text not in result:
                result.append(shorten(text, int(lim["reason_chars"])))
            if len(result) >= minimum:
                break
    if len(result) < minimum and exp.pwin is not None:
        result.append(t["pwin"].format(pwin=f"{exp.pwin:.1%}"))
    if len(result) < minimum and deck is not None and deck.total > 0:
        result.append(t["deck_context"].format(total=deck.total))

    from .data_loader import load_explain_rules
    removal_cfg = load_explain_rules().get("unremovable") or {}
    # v5.8：卡组评估面板不再显示「无法删除 / 带永恒」专块。

    persona_name = ""
    try:
        from .persona import get_local_persona
        persona_name = str(get_local_persona().get("name") or "")
    except Exception:
        persona_name = ""
    # 语气在「设置」里选；底部不再重复写语气名。
    disclaimer = str(t.get("disclaimer") or "")

    kind = str(getattr(exp, "kind", "") or "")
    scores = _score_lines(exp)
    panel = {
        "recommended_row": None if rec is None else rec.row,
        "recommendation": recommendation,
        "why_title": t["why"],
        "why": result,
        "deck_title": t["deck_title"].format(total=deck.total) if deck is not None else "",
        "deck": sections,
        "deck_score": _deck_score(deck),
        "disclaimer": disclaimer,
        "persona": persona_name,
        "tab_explain": t.get("tab_explain") or "思路讲解",
        "tab_deck": t.get("tab_deck") or "卡组评估",
        "kind": kind,
        "in_combat": kind == "COMBAT",
        "token_line": "本局 token：合计 0（输入 0 / 输出 0）",
        "chat_user": "",
        "chat_reply": "",
        "api_thoughts": [],
        "api_result": False,
        "preset_scores": scores,
        "preset_title": "预设讲解（含卡牌评分）",
    }
    # v6.0 补充：单人选牌奖励附上通用选牌参考。只补充说明，不改变推荐。
    try:
        from .pick_guide import build_pick_ref
        ref = build_pick_ref(exp)
        if ref:
            panel["pick_ref"] = ref
    except Exception:
        pass
    return _reword_panel(panel)
