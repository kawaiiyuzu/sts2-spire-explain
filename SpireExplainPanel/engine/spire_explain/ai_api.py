# -*- coding: utf-8 -*-
"""可选的 AI 接口讲解层：改写讲解文字与黄条说法；官方选哪一项不变。可聊天、可有个人想法，黄条仍写官方推荐。

mode=local（默认）：本地规则模板讲解，不联网。
mode=api：调用用户自己的 AI 接口（OpenAI 兼容 / Anthropic / Gemini）。
调用失败、超时、密钥错误等情况一律退回本地讲解，并在面板底部提示。
模式、厂商、模型、提示词都在可替换的 ai_explain.json / ai_providers.json 中。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .data_loader import data_dir

_REC_RULE = ("recommendation 写面板顶部黄条的开头：一句话说出模型数据给出的同一个选项，有位置时带上；黄条像对玩家说话，不要写出「推荐位置」「要选的位置」这类字段名，也不要写「官方推荐」「官方结果」。"
             "意思是模型数据显示这一项更优，可以自然地说，不要每次套同一句。不能换成别的选项，不要把「选择」「拿牌」叠在一起。JSON 里加上 recommendation 字段，不超过40字。"
             "why 是接着聊的想法，会显示在黄条里；下面的预设评分不要改写。")

_cooldown_until = 0.0
_cooldown_reason = "network"
_lock = threading.Lock()


class ApiError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _mod_root() -> Path | None:
    root = data_dir().parents[2]
    return root if root.name == "SpireExplainPanel" else None


def _locate(name: str) -> Path | None:
    root = _mod_root()
    if root is not None and (root / name).is_file():
        return root / name
    p = data_dir() / name
    return p if p.is_file() else None


def _read(name: str) -> dict[str, Any] | None:
    p = _locate(name)
    if p is None:
        return None
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    return data if isinstance(data, dict) else None


_PROMPT_KEYS = (
    "system_prompt", "user_prompt", "chat_style_rule", "opinion_rule",
    "recommendation_rule", "chat_reply_rule",
)


def _upgrade_shipped_prompts(cfg: dict[str, Any], shipped: dict[str, Any]) -> dict[str, Any]:
    """升级会保留用户的 ai_explain.json。若里面的提示词仍是旧版随包原文，就在内存里换成新版精简提示词。

    用户自己改过的提示词不会被替换。不改用户的配置文件。
    """
    legacy = shipped.get("legacy_prompts") or {}
    if not isinstance(legacy, dict):
        return cfg
    out = dict(cfg)
    for key in _PROMPT_KEYS:
        olds = legacy.get(key) or []
        if key in out and key in shipped and isinstance(olds, list) and str(out.get(key)) in [str(x) for x in olds]:
            out[key] = shipped[key]
    return out


def load_config() -> dict[str, Any]:
    """每次调用都重新读文件，改完提示词后下一次调用就生效。

    升级时会保留用户原来的 ai_explain.json。旧文件里没有的提示词字段，
    用随包附带的 ai_explain.json 补上；旧文件里已有的字段不覆盖。
    """
    try:
        cfg = _read("ai_explain.json") or {}
    except Exception:
        return {"mode": "api", "_broken": True}
    try:
        shipped_path = data_dir() / "ai_explain.json"
        used = _locate("ai_explain.json")
        if shipped_path.is_file() and used is not None and used.resolve() != shipped_path.resolve():
            shipped = json.loads(shipped_path.read_text(encoding="utf-8-sig"))
            if isinstance(shipped, dict):
                cfg = dict(cfg)
                for key in _PROMPT_KEYS:
                    if key not in cfg and key in shipped:
                        cfg[key] = shipped[key]
                cfg = _upgrade_shipped_prompts(cfg, shipped)
    except Exception:
        pass
    return cfg


def load_providers() -> dict[str, Any]:
    try:
        return (_read("ai_providers.json") or {}).get("providers") or {}
    except Exception:
        return {}


def resolve(cfg: dict[str, Any]) -> dict[str, Any]:
    pid = str(cfg.get("provider") or "").strip().lower()
    providers = load_providers()
    if pid not in providers:
        raise ApiError("config")
    p = dict(providers[pid])
    p["id"] = pid
    for k in ("model", "base_url"):
        if str(cfg.get(k) or "").strip():
            p[k] = str(cfg[k]).strip()
    p["format"] = str(p.get("format") or "openai").lower()
    if not p.get("base_url") or not p.get("model"):
        raise ApiError("config")
    return p


def _read_key_file(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except Exception:
        return ""
    for line in text.splitlines():
        line = line.strip().strip('"').strip("'")
        if line and not line.startswith("#"):
            if "=" in line and line.split("=", 1)[0].strip().upper().endswith("KEY"):
                line = line.split("=", 1)[1].strip().strip('"').strip("'")
            return line
    return ""


def find_api_key(cfg: dict[str, Any], provider: dict[str, Any]) -> str:
    envs = [str(cfg.get("api_key_env") or "SPIRE_EXPLAIN_API_KEY"), str(provider.get("key_env") or "")]
    for env in envs:
        if env and (os.environ.get(env) or "").strip():
            return os.environ[env].strip()
    bases = [b for b in (_mod_root(), data_dir(), data_dir().parents[3]) if b]
    for name in cfg.get("api_key_files") or ["api_key.txt"]:
        for base in bases:
            key = _read_key_file(Path(base) / str(name))
            if key:
                return key
    return ""


def _pct(x: Any) -> str | None:
    try:
        return f"{float(x) * 100:.1f}%"
    except Exception:
        return None


_ROLE_ZH = {"damage": "输出", "block": "防御", "draw": "过牌", "energy": "能量", "debuff": "削弱", "scale": "成长"}


def build_facts(exp: Any, panel: dict[str, Any], frame: Any = None) -> dict[str, Any]:
    from . import reasons

    lim = load_config().get("limits") or {}
    rec = exp.recommended
    facts: dict[str, Any] = {
        "决策类型": exp.kind_zh,
        "模型数据": panel.get("recommendation"),
        "角色": exp.model_name,
        "估计通关率": _pct(exp.pwin),
    }
    options = []
    named_rows: dict[int, dict[str, Any]] = {}
    _named_enemies: list[dict[str, Any]] = []
    for a in exp.ranked[: int(lim.get("max_options", 8))]:
        item: dict[str, Any] = {"选项": _api_option_label(a, exp), "概率": _pct(a.prob)}
        if rec is not None and a.row == rec.row:
            item["模型数据"] = True
        if a.banned:
            item["不可选"] = True
        try:
            desc = reasons.describe(a, frame)
            if desc and "没有记录" not in desc:
                item["效果"] = desc
        except Exception:
            pass
        named_rows[a.row] = item
        options.append(item)
    facts["全部选项"] = options

    try:
        from .combat_facts import read_combat
        combat = read_combat(frame, None)
        if combat.get("in_combat") or combat.get("enemies"):
            enemies = combat.get("enemies") or []
            try:
                # 这里拿不到词表，补上怪物中文名，免得效果里只写「第1只敌人」。
                enemies = _enemies_with_names(frame, _legal(exp))
            except Exception:
                pass
            facts["战斗"] = {
                "回合": combat.get("round"),
                "玩家": combat.get("player") or {},
                "敌人": enemies,
            }
            _named_enemies = enemies
    except Exception:
        pass

    deck = exp.deck
    if deck is not None:
        d: dict[str, Any] = {
            "张数": deck.total,
            "血量": None if deck.hp is None else (f"{deck.hp}/{deck.max_hp}" if deck.max_hp else deck.hp),
            "金币": deck.gold,
            "楼层": deck.floor,
            "各类型张数": deck.by_type,
            "各类作用张数": {_ROLE_ZH.get(k, k): v for k, v in (deck.roles or {}).items()},
            "诅咒和状态牌": deck.curses + deck.statuses,
            "基础牌": deck.basics,
            "评分较高的牌": deck.strong_cards,
            "评分较低的牌": deck.weak_cards,
            "带永恒无法删除的牌": deck.eternal_cards,
        }
        facts["当前卡组"] = {k: v for k, v in d.items() if v not in (None, [], {}, "")}
    # 不再附上整段本地讲解原文，避免重复；卡组缺口用下面几句本地评估概括。
    deck_notes = {str(x.get("title")): x.get("text") for x in panel.get("deck") or [] if isinstance(x, dict)}
    gaps_text = "；".join(str(deck_notes[k]) for k in ("不足之处", "弱在哪") if deck_notes.get(k))
    if gaps_text:
        facts["卡组缺口"] = gaps_text
    if exp.ux_guard_note:
        facts["备注"] = exp.ux_guard_note
    # 位置事实：地图房间从左往右第几个、同名怪第几只，供黄条和理由写清位置。
    try:
        pos = position_facts(exp, frame)
        if pos.get("推荐位置"):
            facts["要选的位置"] = pos["推荐位置"]
        by_row = pos.get("各选项位置") or {}
        if by_row:
            for a, item in zip(exp.ranked[: int(lim.get("max_options", 8))], options):
                if a.row in by_row:
                    item["位置"] = by_row[a.row]
    except Exception:
        pass
    # 效果里的目标若只写成「第N只敌人」，换成带名字和第几只的说法。
    try:
        if _named_enemies:
            from .combat_facts import target_phrase
            for a in exp.ranked:
                item = named_rows.get(a.row)
                row = reasons.meta(a).get("target_creature_row")
                if item is None or row is None or "效果" not in item:
                    continue
                phrase = target_phrase(_named_enemies, int(row))
                if phrase:
                    item["效果"] = re.sub(r"目标是第\d+只敌人", "目标是" + phrase, item["效果"])
    except Exception:
        pass
    try:
        _annotate_choice_facts(facts, exp, frame, named_rows)
    except Exception:
        pass
    facts = {k: v for k, v in facts.items() if v not in (None, "", [], {})}
    try:
        facts = compact_facts(facts, exp)
    except Exception:
        pass
    return facts


# ---- v5.8.1：精简每次发给 API 的局面资料，减少输入 token ----

_EFFECT_LIMIT = 70
_GAP_LIMIT = 90


def _shorten_text(text: Any, limit: int) -> str:
    t = str(text or "")
    if len(t) <= limit:
        return t
    cut = t[:limit]
    pos = max(cut.rfind("。"), cut.rfind("；"), cut.rfind("，"))
    if pos >= limit // 2:
        return cut[: pos + 1].rstrip("，；") + ("" if cut[pos] == "。" else "…")
    return cut.rstrip("，；。") + "…"


def compact_facts(facts: dict[str, Any], exp: Any = None) -> dict[str, Any]:
    """去掉重复或对讲解帮助不大的字段，保留推荐项、主要备选、目标、位置、血量和卡组缺口。"""
    f = dict(facts)
    kind = str(getattr(exp, "kind", "") or "")
    # 顶部「模型数据」是本地推荐句，和选项里标了「模型数据」的那一项重复。
    options = [dict(o) for o in (f.get("全部选项") or []) if isinstance(o, dict)]
    if any(o.get("模型数据") for o in options):
        f.pop("模型数据", None)
    # 角色整局不变；估计通关率对「为什么这样选」帮助不大。
    f.pop("角色", None)
    f.pop("估计通关率", None)
    # 选项：保留推荐项和概率最高的几个备选，最多 4 个，保持原来的顺序。
    if len(options) > 4:
        def prob(o: dict[str, Any]) -> float:
            try:
                return float(str(o.get("概率") or "0").rstrip("%"))
            except Exception:
                return 0.0
        keep = {i for i, o in enumerate(options) if o.get("模型数据")}
        for i in sorted(range(len(options)), key=lambda i: -prob(options[i])):
            if len(keep) >= 4:
                break
            keep.add(i)
        options = [o for i, o in enumerate(options) if i in keep]
    for o in options:
        if "效果" in o:
            eff = str(o["效果"])
            label = str(o.get("选项") or "")
            # 效果开头重复写一遍选项名，去掉。
            core = label
            for pre in ("拿牌", "打出", "购买", "升级", "选择牌", "选择"):
                if core.startswith(pre):
                    core = core[len(pre):]
                    break
            core = core.split("(", 1)[0].split("（", 1)[0].strip()
            if core.startswith("「") and eff.startswith(core):
                rest = eff[len(core):]
                rest = re.sub(r"^（[^）]*）", "", rest)
                rest = rest.lstrip("：:，, ")
                if rest:
                    eff = rest
            o["效果"] = _shorten_text(eff, _EFFECT_LIMIT)
        # 位置和选项名重复时不再单列。
        if "位置" in o and str(o["位置"]) and str(o["位置"]) in str(o.get("选项") or ""):
            o.pop("位置", None)
    if options:
        f["全部选项"] = options
    # 推荐位置若已经写在推荐选项里，就不再重复。
    rec_opt = next((o for o in options if o.get("模型数据")), None)
    pos = str(f.get("要选的位置") or "")
    if f.get("推荐目标") and f.get("推荐目标") == pos and "要选的位置" in f:
        f.pop("推荐目标", None)
    deck = f.get("当前卡组")
    if isinstance(deck, dict):
        d = dict(deck)
        # 各类型张数和各类作用张数意思接近，只留各类作用；缺口里已经写了数量。
        d.pop("各类型张数", None)
        d.pop("楼层", None)
        if kind != "SHOP":
            d.pop("金币", None)
        for key in ("评分较高的牌", "评分较低的牌"):
            if isinstance(d.get(key), list) and len(d[key]) > 3:
                d[key] = d[key][:3]
        # 永恒牌名单保留，规则要用。
        f["当前卡组"] = d
    if "卡组缺口" in f:
        f["卡组缺口"] = _shorten_text(f["卡组缺口"], _GAP_LIMIT)
    combat = f.get("战斗")
    if isinstance(combat, dict):
        c = dict(combat)
        enemies = []
        for e in c.get("敌人") or []:
            if isinstance(e, dict):
                enemies.append({k: v for k, v in e.items() if k not in ("row", "pos") and v not in (None, "")})
            else:
                enemies.append(e)
        if enemies:
            c["敌人"] = enemies
        else:
            c.pop("敌人", None)
        if not c.get("玩家"):
            c.pop("玩家", None)
        if c.get("回合") in (0, None):
            c.pop("回合", None)
        if c:
            f["战斗"] = c
        else:
            f.pop("战斗", None)
    if f.get("可选数量") == 1:
        f["可选情况"] = "只有一个能选的操作，开头直接说这一步做什么。"
    return {k: v for k, v in f.items() if v not in (None, "", [], {})}


def _enemies_with_names(frame: Any, legal: list[Any]) -> list[dict[str, Any]]:
    """读场上敌人；这里拿不到词表，名字用动作上已记好的怪物中文名按编号补上。"""
    from . import reasons
    from .combat_facts import read_combat

    enemies = [dict(e) for e in (read_combat(frame, None).get("enemies") or [])]
    try:
        from spire.schema import CreatureCol, Table  # type: ignore
        creatures = frame.table(int(Table.CREATURES))
    except Exception:
        creatures = None
    if creatures is None:
        return enemies
    names: dict[int, str] = {}
    by_row: dict[int, str] = {}
    for a in legal:
        m = reasons.meta(a)
        row = m.get("target_creature_row")
        if row is None or not m.get("target_monster_zh"):
            continue
        by_row[int(row)] = str(m["target_monster_zh"])
        try:
            names[int(creatures[int(row)][int(CreatureCol.MODEL_ID)])] = str(m["target_monster_zh"])
        except Exception:
            pass
    for e in enemies:
        if e.get("name"):
            continue
        if e.get("row") in by_row:
            e["name"] = by_row[int(e["row"])]
            continue
        try:
            mid = int(creatures[int(e["row"])][int(CreatureCol.MODEL_ID)])
        except Exception:
            continue
        e["name"] = names.get(mid) or f"monster#{mid}"
    return enemies


def _legal(exp: Any) -> list[Any]:
    rec = exp.recommended
    return [a for a in exp.ranked if not a.banned or a is rec]


def position_facts(exp: Any, frame: Any = None) -> dict[str, Any]:
    """复用本地讲解的 room_phrase / target_phrase，给出每个选项的位置说法。"""
    from . import reasons

    legal = _legal(exp)
    out: dict[int, str] = {}
    enemies = None
    for a in legal:
        m = reasons.meta(a)
        if m.get("point_type"):
            phrase = reasons.room_phrase(a, legal)
            if phrase and "从左往右" in phrase:
                out[a.row] = phrase
        elif m.get("target_creature_row") is not None and frame is not None:
            try:
                if enemies is None:
                    enemies = _enemies_with_names(frame, legal)
                from .combat_facts import target_phrase
                phrase = target_phrase(enemies, int(m["target_creature_row"]))
                if not phrase:
                    phrase = str(m.get("target_monster_zh") or "")
                # 同名怪写成「第N只名字」；名字不同时 target_phrase 只给名字。
                # 以前只保留以「第」开头的说法，名字不同的目标就被丢掉了。
                if phrase and len(enemies or []) >= 2:
                    out[a.row] = phrase
                elif phrase and phrase.startswith("第"):
                    out[a.row] = phrase
            except Exception:
                pass
    rec = exp.recommended
    return {"推荐位置": out.get(rec.row) if rec is not None else None, "各选项位置": out}


def _request(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    h = {"Content-Type": "application/json", "Accept": "application/json"}
    h.update(headers)
    req = urllib.request.Request(url, data=data, method="POST", headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b""
        return e.code, body


def _is_anthropic_official(provider: dict[str, Any]) -> bool:
    host = urllib.parse.urlparse(str(provider.get("base_url") or "")).hostname or ""
    return host == "api.anthropic.com" or host.endswith(".anthropic.com")


def _wants_prompt_cache_key(provider: dict[str, Any], cfg: dict[str, Any]) -> bool:
    flag = provider.get("prompt_cache_key", cfg.get("prompt_cache_key"))
    if isinstance(flag, bool):
        return flag
    host = urllib.parse.urlparse(str(provider.get("base_url") or "")).hostname or ""
    pid = str(provider.get("id") or "").lower()
    return pid == "xai" or host in ("api.x.ai", "api.grok.com") or host.endswith(".x.ai")


def _build_request(cfg, provider, key, system, user):
    fmt = provider["format"]
    base = str(provider["base_url"]).rstrip("/")
    model = str(provider["model"])
    max_tokens = int(cfg.get("max_tokens") or 600)
    if fmt == "anthropic":
        url = base + ("" if base.endswith("/v1") else "/v1") + "/messages"
        # Anthropic 需要在稳定的 system 块上标 cache_control 才会写入前缀缓存（太短时会被忽略，不报错）。
        # 只对官方 Anthropic 地址加；其他兼容接口保持原来的字符串写法。
        sys_field: Any = system
        if _is_anthropic_official(provider) and cfg.get("anthropic_cache_control", True) and system.strip():
            sys_field = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
        payload = {"model": model, "max_tokens": max_tokens, "system": sys_field,
                   "messages": [{"role": "user", "content": user}]}
        headers = {"anthropic-version": str(provider.get("anthropic_version") or "2023-06-01")}
        if key:
            headers["x-api-key"] = key
    elif fmt == "gemini":
        url = base + "/models/" + urllib.parse.quote(model, safe="") + ":generateContent"
        payload = {"systemInstruction": {"parts": [{"text": system}]},
                   "contents": [{"role": "user", "parts": [{"text": user}]}],
                   "generationConfig": {"maxOutputTokens": max_tokens, "responseMimeType": "application/json"}}
        headers = {"x-goog-api-key": key} if key else {}
    elif fmt == "openai":
        url = base + "/chat/completions"
        payload = {"model": model, "stream": False,
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                   "max_tokens": max_tokens}
        headers = {"Authorization": "Bearer " + key} if key else {}
    else:
        raise ApiError("config")
    if fmt == "openai" and _wants_prompt_cache_key(provider, cfg):
        # xAI 文档建议带固定的 prompt_cache_key，让同一前缀的请求落到同一台服务器，提高命中率。
        # 键只由稳定的 system 内容算出，不含时间、随机数或局面。
        payload["prompt_cache_key"] = "spire-explain-" + hashlib.sha256(system.encode("utf-8")).hexdigest()[:24]
    if cfg.get("temperature") is not None and fmt != "gemini":
        payload["temperature"] = cfg["temperature"]
    for extra in (provider.get("extra_body"), cfg.get("extra_body")):
        if isinstance(extra, dict):
            payload.update(extra)
    return url, payload, headers


def _extract(fmt: str, body: bytes) -> str:
    data = json.loads(body.decode("utf-8"))
    if fmt == "anthropic":
        return "".join(str(b.get("text") or "") for b in data.get("content") or [] if isinstance(b, dict))
    if fmt == "gemini":
        parts = data["candidates"][0]["content"]["parts"]
        return "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought"))
    msg = data["choices"][0]["message"]
    content = msg.get("content")
    if isinstance(content, list):
        return "".join(str(c.get("text") or "") for c in content if isinstance(c, dict))
    return str(content or "")


def _parse_json(text: str) -> dict[str, Any]:
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.S)
    parsed = json.loads(m.group(0) if m else text)
    if not isinstance(parsed, dict):
        raise ValueError
    return parsed



def slang_hint() -> str:
    """只取社区梗的短用法说明，不把整表塞进请求。"""
    try:
        data = _read('community_slang.json') or {}
        hint = str(data.get('usage_hint') or '').strip()
        return hint
    except Exception:
        return ''


def _int_or_none(x: Any) -> int | None:
    if x is None or isinstance(x, bool):
        return None
    try:
        return int(x)
    except Exception:
        return None


def _cached_tokens(u: dict[str, Any]) -> int | None:
    """读各家返回的缓存命中数；都没有就返回 None，不编造。

    DeepSeek：prompt_cache_hit_tokens
    OpenAI / xAI 等 OpenAI 兼容：prompt_tokens_details.cached_tokens（Responses 风格为 input_tokens_details.cached_tokens）
    Anthropic：cache_read_input_tokens
    Gemini：cachedContentTokenCount
    其他兼容接口偶尔用 cached_tokens / prompt_cache_hit_tokens。
    """
    for key in ("prompt_cache_hit_tokens", "cache_read_input_tokens", "cachedContentTokenCount",
                "cached_content_token_count", "cached_tokens"):
        v = _int_or_none(u.get(key))
        if v is not None:
            return v
    for key in ("prompt_tokens_details", "input_tokens_details"):
        d = u.get(key)
        if isinstance(d, dict):
            v = _int_or_none(d.get("cached_tokens"))
            if v is not None:
                return v
    return None


def _extract_usage(fmt: str, body: bytes) -> dict[str, int] | None:
    """从接口响应里读 token；没有 usage 就返回 None，不编造。缓存命中数只在接口给出时才带上。"""
    try:
        data = json.loads(body.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    pt = ct = tt = None
    if fmt == "openai":
        u = data.get("usage") or {}
        if not isinstance(u, dict) or not u:
            return None
        pt, ct, tt = u.get("prompt_tokens"), u.get("completion_tokens"), u.get("total_tokens")
        if pt is None and ct is None and u.get("input_tokens") is not None:
            pt, ct = u.get("input_tokens"), u.get("output_tokens")
    elif fmt == "anthropic":
        u = data.get("usage") or {}
        if not isinstance(u, dict) or not u:
            return None
        pt, ct = u.get("input_tokens"), u.get("output_tokens")
        # Anthropic 的 input_tokens 不含缓存读写的部分，合计时补上，免得少算。
        extra = (_int_or_none(u.get("cache_read_input_tokens")) or 0) + (_int_or_none(u.get("cache_creation_input_tokens")) or 0)
        if pt is not None or ct is not None:
            pt = int(pt or 0) + extra
            tt = int(pt) + int(ct or 0)
    else:
        u = data.get("usageMetadata") or data.get("usage") or {}
        if not isinstance(u, dict) or not u:
            return None
        pt = u.get("promptTokenCount", u.get("prompt_tokens"))
        ct = u.get("candidatesTokenCount", u.get("completion_tokens"))
        tt = u.get("totalTokenCount", u.get("total_tokens"))
        if tt is None and (pt is not None or ct is not None):
            tt = int(pt or 0) + int(ct or 0)
    cached = _cached_tokens(u)
    if pt is None and ct is None and tt is None:
        if cached is None:
            return None
        pt = ct = tt = 0
    out: dict[str, int] = {
        "prompt_tokens": int(pt or 0),
        "completion_tokens": int(ct or 0),
        "total_tokens": int(tt if tt is not None else int(pt or 0) + int(ct or 0)),
    }
    if cached is not None:
        out["cached_tokens"] = cached
    return out


# v5.6：等待时间。旧版默认 4 秒，陪玩回复经常来不及，容易被当成掉线。
# 升级会保留用户原来的 ai_explain.json，所以旧默认值 4 在程序里按新默认处理；
# 用户自己改成别的值则照用。上限保证在桥接层杀掉讲解程序之前先退回本地讲解。
DEFAULT_TIMEOUT_SECONDS = 16.0
LEGACY_DEFAULT_TIMEOUT_SECONDS = 4.0
MAX_TIMEOUT_SECONDS = 20.0
MIN_TIMEOUT_SECONDS = 2.0


def api_timeout(cfg: dict[str, Any]) -> float:
    raw = cfg.get("timeout_seconds")
    try:
        t = float(raw) if raw is not None else DEFAULT_TIMEOUT_SECONDS
    except Exception:
        t = DEFAULT_TIMEOUT_SECONDS
    if abs(t - LEGACY_DEFAULT_TIMEOUT_SECONDS) < 1e-9 and not cfg.get("keep_short_timeout"):
        t = DEFAULT_TIMEOUT_SECONDS
    return max(MIN_TIMEOUT_SECONDS, min(MAX_TIMEOUT_SECONDS, t))


def failure_cooldown(cfg: dict[str, Any]) -> float:
    """v5.6：失败后默认不再冷却，下一步自己再试接口，不用靠 SL 重启。

    旧配置里的默认值 30 秒按 0 处理；用户明确写了别的正数时，最多冷却 5 秒。
    """
    raw = cfg.get("cooldown_seconds_after_failure")
    try:
        c = float(raw) if raw is not None else 0.0
    except Exception:
        c = 0.0
    if c <= 0 or abs(c - 30.0) < 1e-9:
        return 0.0
    return min(c, 5.0)


def build_prompts(cfg: dict[str, Any], facts: dict[str, Any], chat_message: str | None = None) -> tuple[str, str]:
    """system 只放稳定内容（规则、语气、人格），局面和聊天放在 user 里，方便各家前缀缓存命中。"""
    from .persona import get_persona, provider_api_style
    persona = get_persona()
    style = provider_api_style(str(cfg.get("provider") or ""))
    if style is None:
        style = str(persona.get("api_style_block") or persona.get("style") or "")
    system = str(cfg.get("system_prompt") or "").replace("{persona_style}", style)
    if "{persona_style}" not in str(cfg.get("system_prompt") or "") and style:
        system = style + "\n" + system
    # 旧版 ai_explain.json 升级时会保留，里面的提示没要求写黄条；这里补一句，不改用户的配置文件。
    rec_rule = str(cfg.get("recommendation_rule") or "").strip()
    if rec_rule and "recommendation" not in system:
        system = system + "\n" + rec_rule
    # 聊天口吻 + 社区梗短提示；允许个人偏好，但黄条仍写官方推荐。
    # 聊天口吻始终取配置文件里的 chat_style_rule，改文件后下一次调用生效。
    chat_rule = str(cfg.get("chat_style_rule") or "").strip()
    if chat_rule and chat_rule not in system:
        system = system + "\n" + chat_rule
    hint = slang_hint()
    if "{slang_hint}" in system:
        system = system.replace("{slang_hint}", ("\n" + hint) if hint else "")
    elif hint and hint not in system:
        system = system + "\n" + hint
    opinion = str(cfg.get("opinion_rule") or "").strip()
    if opinion and opinion not in system:
        system = system + "\n" + opinion
    if _V58_RULES not in system and not all(k in system for k in ("我私心", "建筑师", "建议升级")):
        system = system + "\n" + _V58_RULES
    user = str(cfg.get("user_prompt") or "{facts}").replace(
        "{facts}", json.dumps(facts, ensure_ascii=False, separators=(",", ":"))
    )
    if chat_message:
        user = user + "\n玩家刚才说：" + str(chat_message).strip()
        chat_follow = str(cfg.get("chat_reply_rule") or "").strip()
        if chat_follow:
            user = user + "\n" + chat_follow
    return system, user


def _send_once(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["result"] = _request(url, payload, headers, timeout)
        except (socket.timeout, TimeoutError):
            box["error"] = "timeout"
        except urllib.error.URLError as e:
            box["error"] = "timeout" if isinstance(e.reason, (socket.timeout, TimeoutError)) else "network"
        except Exception:
            box["error"] = "network"

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise ApiError("timeout")
    if "error" in box:
        raise ApiError(box["error"])
    return box["result"]


def _call(cfg, provider, key, facts, *, chat_message: str | None = None) -> tuple[dict[str, Any], dict[str, int] | None]:
    system, user = build_prompts(cfg, facts, chat_message)
    return _call_prepared(cfg, provider, key, system, user)


def _call_prepared(cfg, provider, key, system: str, user: str) -> tuple[dict[str, Any], dict[str, int] | None]:
    timeout = api_timeout(cfg)
    url, payload, headers = _build_request(cfg, provider, key, system, user)
    deadline = time.monotonic() + timeout
    status, body = _send_once(url, payload, headers, timeout)
    if status == 400 and payload.get("system") and isinstance(payload.get("system"), list) and \
            b"cache_control" in body:
        # 兼容 Anthropic 格式但不认 cache_control 的接口：去掉这个字段，在剩余时间内再试一次。
        plain = dict(payload)
        plain["system"] = system
        left = deadline - time.monotonic()
        if left > 0.5:
            status, body = _send_once(url, plain, headers, left)
    if status == 400 and "prompt_cache_key" in payload and b"prompt_cache_key" in body:
        plain = dict(payload)
        plain.pop("prompt_cache_key", None)
        left = deadline - time.monotonic()
        if left > 0.5:
            status, body = _send_once(url, plain, headers, left)
    low = body[:2000].decode("utf-8", "replace").lower()
    if status in (401, 403):
        raise ApiError("auth")
    if status == 402 or (status == 400 and ("balance" in low or "insufficient" in low or "余额" in low)):
        raise ApiError("balance")
    if status == 429:
        raise ApiError("balance" if ("quota" in low or "balance" in low or "余额" in low) else "rate")
    if status == 404:
        raise ApiError("not_found")
    if status != 200:
        raise ApiError("http")
    usage = _extract_usage(provider["format"], body)
    try:
        return _parse_json(_extract(provider["format"], body)), usage
    except Exception:
        raise ApiError("bad_response")



def _clean(s: Any, limit: int) -> str:
    from .ingame import shorten

    if not isinstance(s, str):
        return ""
    s = re.sub(r"\s+", " ", s.replace("**", "")).strip().lstrip("•·- ").strip()
    return shorten(s, limit) if s else ""



def _eternal_names(panel: dict[str, Any]) -> list[str]:
    names = []
    for s in panel.get("deck") or []:
        if not isinstance(s, dict) or s.get("key") != "eternal":
            continue
        text = str(s.get("text") or "")
        for part in text.replace("。", "；").split("；"):
            part = part.strip()
            if "永恒" in part or "无法删除" in part:
                # 取「带永恒」前的牌名片段
                name = part.split("带永恒")[0].split("无法删除")[0].strip(" ：:")
                if name:
                    names.append(name)
    return names


def _mentions_delete_eternal(text: str, eternal_names: list[str]) -> bool:
    t = str(text or "")
    if not t:
        return False
    if "永恒" in t and any(k in t for k in ("删除", "删掉", "移除", "去掉")):
        return True
    for name in eternal_names:
        if name and name in t and any(k in t for k in ("删除", "删掉", "移除", "去掉")):
            return True
    return False


def _sanitize_eternal(panel: dict[str, Any], local_panel: dict[str, Any]) -> dict[str, Any]:
    """程序层拦截：API 改写后的弱项/接下来/理由若建议删除永恒牌，则退回本地对应字段。"""
    eternal_sec = None
    for s in local_panel.get("deck") or []:
        if isinstance(s, dict) and s.get("key") == "eternal":
            eternal_sec = dict(s)
            break
    names = _eternal_names(local_panel)
    new = dict(panel)
    # 永恒区块始终用本地
    deck = []
    for s in new.get("deck") or []:
        s = dict(s)
        if s.get("key") == "eternal" and eternal_sec is not None:
            deck.append(eternal_sec)
            continue
        if s.get("key") in ("weakness", "next") and _mentions_delete_eternal(s.get("text"), names):
            # 退回本地同 key
            local = next((dict(x) for x in (local_panel.get("deck") or []) if isinstance(x, dict) and x.get("key") == s.get("key")), None)
            deck.append(local if local else s)
        else:
            deck.append(s)
    if eternal_sec is not None and not any(x.get("key") == "eternal" for x in deck):
        deck.append(eternal_sec)
    new["deck"] = deck
    why = []
    for line in new.get("why") or []:
        if _mentions_delete_eternal(line, names):
            continue
        why.append(line)
    if why:
        new["why"] = why
    return new


_CORE_PREFIXES = ("选择选项", "确认选择", "选择牌", "使用药水", "丢弃药水", "选择", "拿牌", "购买", "打出", "前往", "使用", "丢弃")


def _core(text: Any) -> str:
    """选项的核心名字：去掉「」、开头动词和括号补充。"""
    s = str(text or "").strip()
    s = re.sub(r"（[^）]*）", "", s)
    s = s.replace("「", "").replace("」", "").strip()
    changed = True
    while changed and s:
        changed = False
        for pre in _CORE_PREFIXES:
            if s.startswith(pre) and len(s) > len(pre):
                s = s[len(pre):].strip()
                changed = True
    return s.strip("，。！？：: ")


def _option_cores(a: Any) -> list[str]:
    from . import reasons

    cores = []
    for raw in (getattr(a, "short", ""), getattr(getattr(a, "label", None), "title", "")):
        c = _core(raw)
        if c and len(c) >= 1 and c not in cores:
            cores.append(c)
    m = reasons.meta(a)
    if m.get("point_type"):
        try:
            from .data_loader import map_point_zh
            c = map_point_zh(str(m["point_type"]))
            if c and c not in cores:
                cores.append(c)
        except Exception:
            pass
    if m.get("target_monster_zh"):
        c = str(m["target_monster_zh"])
        if c and c not in cores:
            cores.append(c)
    return cores


def _covered(text: str, core: str, longer: list[str]) -> bool:
    """core 是否在 text 中独立出现（不算只作为更长的别的选项名的一部分出现）。"""
    spans = []
    for other in longer:
        if other != core and core in other:
            start = 0
            while True:
                i = text.find(other, start)
                if i < 0:
                    break
                spans.append((i, i + len(other)))
                start = i + 1
    start = 0
    while True:
        i = text.find(core, start)
        if i < 0:
            return False
        if not any(a <= i and i + len(core) <= b for a, b in spans):
            return True
        start = i + 1



def _plain_recommendation(text: str) -> str:
    """去掉模型把字段名或「官方推荐」写进黄条的说法。"""
    t = str(text or "").strip()
    t = re.sub(r"^(推荐位置|要选的位置)是", "", t)
    t = re.sub(r"[，,]?\s*(?:官方推荐|官方结果|模型数据推荐)[。！!]?$", "。", t)
    t = t.strip("，, ")
    return t


def switched_option(text: str, exp: Any) -> bool:
    """黄条是否明显换成了别的选项：写了别的选项名，却没写官方推荐的选项名。"""
    rec = getattr(exp, "recommended", None)
    if rec is None or not text:
        return False
    rec_cores = _option_cores(rec)
    others: list[str] = []
    for a in exp.ranked:
        if a.row == rec.row:
            continue
        for c in _option_cores(a):
            if c not in rec_cores and c not in others:
                others.append(c)
    # 跳过、结束回合这类动作即使不在当前选项里，写出来也说明换成了别的做法。
    for word in ("跳过", "结束回合"):
        if word not in rec_cores and word not in others:
            others.append(word)
    hit_other = [c for c in others if c in text]
    if not hit_other:
        return False
    all_cores = rec_cores + others
    if any(_covered(text, c, all_cores) for c in rec_cores):
        return False
    return True


def _apply(panel, out, cfg, name, exp=None) -> dict[str, Any]:
    lim = cfg.get("limits") or {}
    why_raw = out.get("why")
    if isinstance(why_raw, str):
        why_raw = [x for x in re.split(r"(?<=[。！？])\s*|\n+", why_raw) if x.strip()]
    if not isinstance(why_raw, list):
        raise ApiError("bad_response")
    why = [w for w in (_clean(x, int(lim.get("why_chars", 110))) for x in why_raw) if w][: int(lim.get("max_why", 4))]
    if not why:
        raise ApiError("bad_response")
    # v5.5：下面的预设理由和卡组评估保持本地原文，模型的想法放到黄条 api_thoughts。
    new = dict(panel)
    new["why"] = list(panel.get("why") or [])
    new["deck"] = [dict(item) if isinstance(item, dict) else item for item in (panel.get("deck") or [])]
    names = _eternal_names(panel)
    new["api_thoughts"] = [line for line in why if not _mentions_delete_eternal(line, names)]
    new["api_result"] = True
    success = (cfg.get("text") or {}).get("success_disclaimer")
    if success:
        new["disclaimer"] = str(success).replace("{provider}", name)
    # 推荐行号永远是官方的。黄条文字可以用模型写的，但只能换说法，不能换成别的选项。
    new["recommended_row"] = panel.get("recommended_row")
    local_rec = str(panel.get("recommendation") or "")
    new["recommendation"] = local_rec
    from .ingame import dedupe_verbs
    model_rec = dedupe_verbs(_clean(out.get("recommendation"), int(lim.get("recommendation_chars", 60))))
    model_rec = _plain_recommendation(model_rec)
    if model_rec:
        bad = False
        try:
            if exp is not None and switched_option(model_rec, exp):
                bad = True
        except Exception:
            bad = True
        if _mentions_delete_eternal(model_rec, _eternal_names(panel)):
            bad = True
        if not bad:
            new["recommendation"] = model_rec
    new["recommendation"] = dedupe_verbs(str(new["recommendation"]))
    return _sanitize_eternal(new, panel)


def _fallback(panel, cfg, reason, name) -> dict[str, Any]:
    text = cfg.get("text") or {}
    if not text.get("reasons"):
        try:
            text = json.loads((data_dir() / "ai_explain.json").read_text(encoding="utf-8-sig")).get("text") or text
        except Exception:
            pass
    notice = str(text.get("fallback_notice") or "{provider} 不可用，已改用本地讲解").replace("{provider}", name or "AI 接口")
    detail = (text.get("reasons") or {}).get(reason)
    new = dict(panel)
    from .ingame import dedupe_verbs
    new["recommendation"] = dedupe_verbs(str(panel.get("recommendation") or ""))
    base = str(panel.get("disclaimer") or "")
    new["disclaimer"] = (base + " " if base else "") + notice + (f"（{detail}）" if detail else "") + "。"
    return new



# ---- v5.4：局外默认调 API；战斗默认本地；「局内怎么打」一次性；本局 token；聊天 ----

OUTSIDE_KINDS = {
    "MAP", "CARD_REWARD", "REWARD", "EVENT", "SHOP", "REST", "TREASURE",
    "BUNDLE", "CONFIRM", "CRYSTAL", "CARD_SELECT",
}


# 战斗中的选牌：牌堆、手牌、手牌升级，以及从给出的几张牌里选一张加入手牌。
_COMBAT_CARD_SELECT_SUBS = {3, 4, 5, 6, 12}


def _frame_in_combat(frame: Any) -> bool:
    if frame is None:
        return False
    try:
        from spire.schema import G  # type: ignore
        return bool(int(frame.gvals[int(G.IN_COMBAT)]))
    except Exception:
        return False


def is_combat_decision(exp: Any, frame: Any = None) -> bool:
    """战斗出牌，以及战斗中途的选牌，都算局内。局外的卡牌奖励和营地升级不算。"""
    kind = str(getattr(exp, "kind", "") or "")
    if kind == "COMBAT":
        return True
    if kind != "CARD_SELECT":
        return False
    if _frame_in_combat(frame):
        return True
    if frame is not None:
        # 局面明确不在战斗：局外选牌（含少数非战斗的三选一）仍可走 API。
        return False
    try:
        sub = int(getattr(exp, "kind_sub", 0) or 0)
    except Exception:
        sub = 0
    # 没拿到局面时：牌堆/手牌选择，以及战斗里常见的「从给出的牌里选一张」，默认当局内，
    # 避免战斗中三选一误调 API。真正的局外卡牌奖励走 CARD_REWARD，不受影响。
    return sub in (3, 4, 5, 6, 12)


def should_use_api(exp: Any, combat_api_once: bool = False, chat_message: str | None = None, frame: Any = None) -> bool:
    """API 模式默认只服务局外决策；战斗需点「局内怎么打」；玩家主动发消息也可调用。"""
    if chat_message and str(chat_message).strip():
        return True
    # v5.8.1：能点的选项只有一个时，默认用本地预设，不调用 API。
    # 玩家主动聊天，或在战斗里主动点「局内怎么打」，仍然调用。
    if not combat_api_once and _selectable_count(exp) <= 1 and getattr(exp, "recommended", None) is not None:
        return False
    # v5.8.3：地图或界面上只有一条能走的路，旁边只剩使用/丢弃药水时，也默认本地。
    # 真正还有另一条路、另一个事件选项或取消时，仍然调用 API。
    if not combat_api_once and only_one_route_with_potion_sides(exp, frame):
        return False
    # v5.8.2：结算奖励界面上「打开卡牌奖励」，以及只多出「丢弃药水」的步骤，默认用本地预设。
    if not combat_api_once and reward_step_uses_local(exp):
        return False
    if is_combat_decision(exp, frame):
        return bool(combat_api_once)
    kind = str(getattr(exp, "kind", "") or "")
    if kind in OUTSIDE_KINDS or not kind:
        return True
    return False


def _action_verb(a: Any) -> str:
    label = getattr(a, "label", None)
    return str(getattr(label, "verb", "") or "")


def _action_option_id(a: Any) -> str:
    label = getattr(a, "label", None)
    meta = getattr(label, "meta", None) or {}
    try:
        return str(meta.get("option_id") or "")
    except Exception:
        return ""


def _legal_actions(exp: Any) -> list[Any]:
    rec = getattr(exp, "recommended", None)
    out = []
    for a in getattr(exp, "ranked", []) or []:
        if getattr(a, "banned", False) and a is not rec:
            continue
        out.append(a)
    return out


def _is_potion_side_action(a: Any) -> bool:
    return _action_verb(a) in ("USE_POTION", "DISCARD_POTION")


def only_one_route_with_potion_sides(exp: Any, frame: Any = None) -> bool:
    """只有一条路或一个主选项，其余能点的只是使用或丢弃药水。

    推荐本身是用药水或丢药水时，仍按原来的规则决定是否调用 API。
    战斗出牌不走这条，避免把局内操作误判成唯一选项。
    """
    if is_combat_decision(exp, frame):
        return False
    rec = getattr(exp, "recommended", None)
    if rec is None or _is_potion_side_action(rec):
        return False
    legal = _legal_actions(exp)
    if len(legal) <= 1:
        return False
    mains = [a for a in legal if not _is_potion_side_action(a)]
    if len(mains) != 1:
        return False
    others = [a for a in legal if a is not rec and getattr(a, "row", None) != getattr(rec, "row", None)]
    return bool(others) and all(_is_potion_side_action(a) for a in others)


def is_forced_single_step(exp: Any, frame: Any = None) -> bool:
    """这一步没有别的真正选择：只有一个能点的操作，或只多出药水旁路。"""
    if getattr(exp, "recommended", None) is None:
        return False
    if _selectable_count(exp) <= 1:
        return True
    return only_one_route_with_potion_sides(exp, frame)


def reward_step_uses_local(exp: Any) -> bool:
    """结算奖励里不需要花 token 的步骤。

    1. 推荐是打开「卡牌奖励」：训练模型几乎总会先打开，真正要判断的是之后的三选一（选哪张或跳过）。
    2. 推荐不是丢药水，而其他能点的选项全都是「丢弃药水」：例如只剩继续和丢药水。
    推荐本身就是丢药水时，仍然调用 API 讲解原因。
    """
    if str(getattr(exp, "kind", "") or "") != "REWARD":
        return False
    rec = getattr(exp, "recommended", None)
    if rec is None:
        return False
    if _action_option_id(rec) == "REWARD_ITEM:Card":
        return True
    if _action_verb(rec) == "DISCARD_POTION":
        return False
    others = [a for a in _legal_actions(exp) if a is not rec]
    return bool(others) and all(_action_verb(a) == "DISCARD_POTION" for a in others)


_state_lock = threading.RLock()
_state: dict[str, Any] | None = None
_state_path_loaded: str | None = None

_TOKEN_ZERO = {
    "prompt": 0, "completion": 0, "total": 0, "have_usage": False, "api_calls": 0,
    "cached": 0, "cache_reported": False, "local_hits": 0,
}


def state_dir() -> Path:
    """状态文件放在模组目录（安装后是 mods/SpireExplainPanel）；源码目录运行时放在 server_addon。"""
    env = (os.environ.get("SPIRE_EXPLAIN_STATE_DIR") or "").strip()
    if env:
        return Path(env)
    root = _mod_root()
    if root is not None:
        return root
    # 源码目录运行时，放到 server_addon 里，不散落到项目根目录。
    return data_dir().parents[1]


def _state_file() -> Path:
    return state_dir() / "run_tokens.json"


def _cache_file() -> Path:
    return state_dir() / "explain_cache.json"


def _read_json_file(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None


def _write_json_file(path: Path, data: Any) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass  # 写不进去也不影响讲解。


def _fresh_state() -> dict[str, Any]:
    st: dict[str, Any] = dict(_TOKEN_ZERO)
    st.update({"character": None, "floor": None, "max_floor": None, "seen": False, "maps": []})
    return st


def _load_state() -> dict[str, Any]:
    global _state, _state_path_loaded
    path = str(_state_file())
    if _state is None or _state_path_loaded != path:
        data = _read_json_file(_state_file())
        st = _fresh_state()
        if isinstance(data, dict):
            for k in st:
                if k in data:
                    st[k] = data[k]
        _state = st
        _state_path_loaded = path
    return _state


def _save_state() -> None:
    if _state is not None:
        _write_json_file(_state_file(), _state)


def _progress(frame: Any) -> tuple[Any, int | None]:
    """取跨 SL 不变的进度：角色和总层数。取不到就返回 None。"""
    if frame is None:
        return None, None
    character = None
    floor = None
    try:
        from spire.schema import G, SeatCol, Table  # type: ignore
        floor = int(frame.gvals[int(G.TOTAL_FLOOR)])
        seats = frame.table(int(Table.SEATS))
        if seats is not None and len(seats) > 0:
            character = int(seats[0][int(SeatCol.CHARACTER_ID)])
    except Exception:
        pass
    if floor is None:
        try:
            floor = int(getattr(frame, "floor"))
        except Exception:
            floor = None
    if character is None:
        character = getattr(frame, "character", None)
    return character, floor


# 开局附近的总层数上限。新一局的第一批局面总层数是 0 或 1。
OPENING_FLOOR_MAX = 1
# 之前这一局至少走到过这么多层，才把「回到开局」当作新开局。
NEW_RUN_MIN_PREV_FLOOR = 3


_MAP_KEEP = 24


def _map_fingerprint(frame: Any) -> str | None:
    """用当前幕的地图布局区分「同一局 SL 回开局」和「真的新开一局」。

    只取格子坐标、房间类型和连线，不取走过没有，所以同一局里 SL 回开局时指纹不变。
    地图不在局面里时返回 None。
    """
    if frame is None:
        return None
    try:
        from spire.schema import G, Table  # type: ignore
        nodes = frame.table(int(Table.MAP_NODES))
        if nodes is None or len(nodes) == 0:
            return None
        act = int(frame.gvals[int(G.ACT_INDEX)])
        asc = int(frame.gvals[int(G.ASCENSION)])
        layout = sorted((int(n[0]), int(n[1]), int(n[2])) for n in nodes)
        edges = frame.table(int(Table.MAP_EDGES))
        ed = sorted((int(e[0]), int(e[1])) for e in edges) if edges is not None else []
        blob = json.dumps({"act": act, "asc": asc, "nodes": layout, "edges": ed}, separators=(",", ":"))
        return f"{act}:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]
    except Exception:
        return None


def _remember_map(st: dict[str, Any], fp: str | None) -> None:
    if not fp:
        return
    maps = st.get("maps")
    if not isinstance(maps, list):
        maps = []
    if fp in maps:
        st["maps"] = maps
        return
    maps = list(maps) + [fp]
    if len(maps) > _MAP_KEEP:
        maps = maps[-_MAP_KEEP:]
    st["maps"] = maps


def _observe_run(frame: Any) -> None:
    """根据局面进度判断是不是新开的一局。不用 episode_id，因为它在 SL 后可能变化。

    清零：角色变了；或总层数回到开局（<=1），而且之前这一局已经走到第 3 层或更远，
    并且当前地图不是这一局已经见过的地图。
    保留：SL 回到同一局开局（地图指纹对得上）；SL 回到同一进度或更早但还没回到开局；
    讲解程序重启；episode_id 变化。
    地图缺失、或这一局还没记下这一幕的地图时，回到开局仍按新开局清零。
    """
    st = _load_state()
    character, floor = _progress(frame)
    if character is None and floor is None:
        return
    fp = _map_fingerprint(frame)
    new_run = False
    if st.get("seen"):
        prev_char = st.get("character")
        if character is not None and prev_char is not None and character != prev_char:
            new_run = True
        prev_max = st.get("max_floor")
        if (
            not new_run and floor is not None and prev_max is not None
            and floor <= OPENING_FLOOR_MAX and int(prev_max) >= NEW_RUN_MIN_PREV_FLOOR
        ):
            known = st.get("maps") if isinstance(st.get("maps"), list) else []
            if fp and fp in known:
                new_run = False
            else:
                new_run = True
    if new_run:
        for k, v in _TOKEN_ZERO.items():
            st[k] = v
        st["max_floor"] = None
        st["maps"] = []
    _remember_map(st, fp)
    if character is not None:
        st["character"] = character
    if floor is not None:
        st["floor"] = floor
        st["max_floor"] = floor if st.get("max_floor") is None else max(int(st["max_floor"]), floor)
    st["seen"] = True
    _save_state()


def reset_run_tokens(episode: Any = None) -> None:
    global _state, _state_path_loaded
    with _state_lock:
        _state = _fresh_state()
        _state_path_loaded = str(_state_file())
        for f in (_state_file(), _cache_file()):
            try:
                f.unlink()
            except Exception:
                pass


def clear_local_cache() -> None:
    with _state_lock:
        try:
            _cache_file().unlink()
        except Exception:
            pass


def note_api_usage(frame: Any, usage: dict[str, int] | None) -> None:
    with _state_lock:
        _observe_run(frame)
        st = _load_state()
        st["api_calls"] = int(st["api_calls"]) + 1
        if usage:
            st["have_usage"] = True
            st["prompt"] = int(st["prompt"]) + int(usage.get("prompt_tokens") or 0)
            st["completion"] = int(st["completion"]) + int(usage.get("completion_tokens") or 0)
            st["total"] = int(st["total"]) + int(usage.get("total_tokens") or 0)
            if usage.get("cached_tokens") is not None:
                st["cache_reported"] = True
                st["cached"] = int(st["cached"]) + int(usage.get("cached_tokens") or 0)
        _save_state()


def note_local_hit(frame: Any) -> None:
    with _state_lock:
        _observe_run(frame)
        st = _load_state()
        st["local_hits"] = int(st.get("local_hits") or 0) + 1
        _save_state()


def token_line() -> str:
    with _state_lock:
        st = dict(_load_state())
    calls = int(st["api_calls"])
    local_hits = int(st.get("local_hits") or 0)
    if calls > 0 and not st["have_usage"]:
        line = "本局 token：暂时统计不到"
    else:
        line = f"本局 token：合计 {int(st['total'])}（输入 {int(st['prompt'])} / 输出 {int(st['completion'])}）"
    if st.get("cache_reported"):
        line += f"，其中缓存命中 {int(st['cached'])}"
    if local_hits > 0:
        line += f"，本地复用 {local_hits} 次"
    return line


# ---- v5.6：本地结果缓存。同一请求已经成功拿到的 API 讲解直接复用，并落到文件，SL 后仍可用。 ----

_CACHE_LIMIT = 300


def _cache_enabled(cfg: dict[str, Any]) -> bool:
    return cfg.get("local_result_cache", True) is not False


def local_cache_key(cfg: dict[str, Any], provider: dict[str, Any], system: str, user: str) -> str:
    blob = json.dumps({
        "mode": str(cfg.get("mode") or ""),
        "provider": provider.get("id"),
        "model": provider.get("model"),
        "base_url": provider.get("base_url"),
        "format": provider.get("format"),
        "system": system,
        "user": user,
    }, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def local_cache_get(key: str) -> dict[str, Any] | None:
    with _state_lock:
        data = _read_json_file(_cache_file())
    if isinstance(data, dict):
        items = data.get("items")
        if isinstance(items, dict) and isinstance(items.get(key), dict):
            return items[key]
    return None


def local_cache_put(key: str, out: dict[str, Any]) -> None:
    with _state_lock:
        data = _read_json_file(_cache_file())
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, dict):
            items = {}
        items.pop(key, None)
        items[key] = out
        while len(items) > _CACHE_LIMIT:
            items.pop(next(iter(items)))
        _write_json_file(_cache_file(), {"items": items})


def _position_already_said(text: str, pos: str) -> bool:
    if pos and pos in text:
        return True
    if "从左往右" in pos and re.search(r"从左往右|左边数第|第\d+个", text):
        return True
    if pos.startswith("第") and "只" in pos and re.search(r"第\d+只", text):
        return True
    # 名字不同时，位置说法就是怪物名。
    if pos and not pos.startswith("第") and "从左往右" not in pos and pos in text:
        return True
    return False


def _add_local_position(panel: dict[str, Any], exp: Any, frame: Any = None) -> dict[str, Any]:
    """黄条还没写位置时，补上从左往右第几个房间，或同名怪的第几只。不改推荐的是哪一项。"""
    text = str(panel.get("recommendation") or "")
    if not text or exp is None:
        return panel
    try:
        pos = str(position_facts(exp, frame).get("推荐位置") or "")
    except Exception:
        return panel
    if not pos or _position_already_said(text, pos):
        return panel
    short = pos
    mpos = re.search(r"从左往右第\s*\d+\s*个", pos)
    if mpos:
        short = mpos.group(0).replace(" ", "")
    note = f"（{short}）"
    if text.endswith(("。", "！", "？")):
        text = text[:-1] + note + text[-1]
    else:
        text = text + note
    out = dict(panel)
    out["recommendation"] = text
    return out


def attach_meta(panel: dict[str, Any], exp: Any, frame: Any = None) -> dict[str, Any]:
    """给面板补上局面类型、战斗标记和本局 token 行，并在黄条缺位置时补上。"""
    from .ingame import _reword_panel
    new = _add_local_position(_reword_panel(dict(panel)), exp, frame)
    kind = str(getattr(exp, "kind", "") or "")
    new["kind"] = kind
    new["in_combat"] = is_combat_decision(exp, frame)
    new = _polish_panel(new, exp, frame)
    # 每个局面都看一次进度，新开局时即使这一步没调 API 也能清零。
    with _state_lock:
        try:
            _observe_run(frame)
        except Exception:
            pass
    new["token_line"] = token_line()
    return new



def _deck_prompt(cfg: dict[str, Any]) -> str:
    prompt = str(cfg.get("deck_analysis_prompt") or "").strip()
    if prompt:
        return prompt
    try:
        shipped = json.loads((data_dir() / "ai_explain.json").read_text(encoding="utf-8-sig"))
        return str(shipped.get("deck_analysis_prompt") or "").strip()
    except Exception:
        return ""


def _deck_facts(exp: Any, panel: dict[str, Any]) -> dict[str, Any]:
    deck = getattr(exp, "deck", None)
    facts: dict[str, Any] = {
        "本地卡组评估": [
            {"标题": s.get("title"), "内容": s.get("text")}
            for s in (panel.get("deck") or []) if isinstance(s, dict)
        ]
    }
    if deck is not None:
        facts["张数"] = deck.total
        facts["已升级"] = deck.upgraded
        facts["平均评分"] = deck.avg_removal_rating
        facts["评分较高的牌"] = list(deck.strong_cards or [])
        facts["评分较低且可以删除的牌"] = list(deck.weak_cards or [])
        facts["带永恒无法删除的牌"] = list(deck.eternal_cards or [])
    return facts


def analyze_deck(panel: dict[str, Any], exp: Any, frame: Any = None) -> dict[str, Any]:
    """玩家点了卡组分析按钮后才调用。不改推荐，也不改本地卡组评估。"""
    cfg = load_config()
    out = dict(panel)
    text = cfg.get("text") or {}
    if str(cfg.get("mode") or "local").strip().lower() != "api":
        out["deck_api_lines"] = [str(text.get("deck_api_local_mode") or "当前是本地模式，没有调用接口。下面仍是本地卡组评估。")]
        return out
    name = "AI 接口"
    try:
        if cfg.get("_broken"):
            raise ApiError("config")
        provider = resolve(cfg)
        name = str(provider.get("name") or provider["id"])
        key = find_api_key(cfg, provider)
        if not key and not provider.get("key_optional"):
            raise ApiError("no_key")
        facts = _deck_facts(exp, panel)
        system, user = build_prompts(cfg, facts, None)
        extra = _deck_prompt(cfg)
        if extra:
            system = system + "\n" + extra
        cache_key = None
        cached = None
        if _cache_enabled(cfg):
            try:
                cache_key = local_cache_key(cfg, provider, system, user)
                cached = local_cache_get(cache_key)
            except Exception:
                cache_key = None
        if cached is not None:
            parsed = cached
            note_local_hit(frame)
        else:
            # 直接发送已经组好的提示，避免重复拼接。
            parsed, usage = _call_prepared(cfg, provider, key, system, user)
            note_api_usage(frame, usage)
        lines = parsed.get("analysis")
        if isinstance(lines, str):
            lines = [lines]
        if not isinstance(lines, list) or not lines:
            lines = parsed.get("why")
        if isinstance(lines, str):
            lines = [lines]
        if not isinstance(lines, list):
            raise ApiError("bad_response")
        cleaned = []
        names = _eternal_names(panel)
        for line in lines:
            item = _clean(line, 90)
            if item and not _mentions_delete_eternal(item, names):
                cleaned.append(item)
        if not cleaned:
            raise ApiError("bad_response")
        if cached is None and cache_key is not None:
            local_cache_put(cache_key, parsed)
        out["deck_api_lines"] = cleaned
        out["deck_api_title"] = "接口分析"
        out["recommended_row"] = panel.get("recommended_row")
        return out
    except Exception:
        out["deck_api_lines"] = [str(text.get("deck_api_failed") or "这次没有完成接口分析，下面仍是本地卡组评估。")]
        out["recommended_row"] = panel.get("recommended_row")
        return out



def analyze_coop(snapshot: dict[str, Any]) -> dict[str, Any]:
    """联机卡组评估：仅在玩家点击「让 API 分析」后调用。不依赖官方推荐。"""
    cfg = load_config()
    text = cfg.get("text") or {}
    out: dict[str, Any] = {"coop_api_lines": []}
    if str(cfg.get("mode") or "local").strip().lower() != "api":
        out["coop_api_lines"] = [str(text.get("coop_api_local_mode") or "当前是本地模式，没有调用接口。下面仍是本地预设判断。")]
        return out
    name = "AI 接口"
    try:
        if cfg.get("_broken"):
            raise ApiError("config")
        provider = resolve(cfg)
        name = str(provider.get("name") or provider["id"])
        key = find_api_key(cfg, provider)
        if not key and not provider.get("key_optional"):
            raise ApiError("no_key")
        players = snapshot.get("players") or []
        me = int(snapshot.get("me") or 0)
        brief = []
        for i, p in enumerate(players):
            if not isinstance(p, dict):
                continue
            who = "你" if i == me else f"队友{i if i < me else i}"
            # 简化编号：按非自己顺序在提示里用「队友」
            deck = p.get("deck") or []
            brief.append({
                "位置": who,
                "角色": p.get("character"),
                "牌数": len(deck) if isinstance(deck, list) else 0,
                "遗物数": len(p.get("relics") or []),
                "药水量": len(p.get("potions") or []),
            })
        facts = {
            "局面": "联机队友评估",
            "层数": snapshot.get("floor"),
            "人数": len(players),
            "玩家摘要": brief,
            "决策": snapshot.get("decision") or {"kind": "none"},
            "要求": [
                "用简洁中文分析全队虚弱、易伤浓度和挂状态联动",
                "指出每位队友卡组的主要优势和缺口",
                "给出当前局外决策的简短建议（如果有）",
                "不要建议删除永恒牌，不要输出无法删除",
                "不要逐条罗列遗物和药水清单",
            ],
        }
        system, user = build_prompts(cfg, facts, None)
        system = system + "\n这是联机评估。请只输出 analysis 字符串数组，每条不超过60字。"
        parsed, usage = _call_prepared(cfg, provider, key, system, user)
        try:
            note_api_usage(None, usage)
        except Exception:
            pass
        lines = parsed.get("analysis") or parsed.get("why") or []
        if isinstance(lines, str):
            lines = [lines]
        if not isinstance(lines, list):
            raise ApiError("bad_response")
        cleaned = []
        for line in lines:
            item = _clean(line, 90)
            if item and "无法删除" not in item:
                cleaned.append(item)
        if not cleaned:
            raise ApiError("bad_response")
        out["coop_api_lines"] = cleaned
        return out
    except Exception:
        out["coop_api_lines"] = [str(text.get("coop_api_failed") or "这次没有完成接口分析，下面仍是本地预设判断。")]
        return out


def enhance_panel(
    panel: dict[str, Any],
    exp: Any,
    frame: Any = None,
    combat_api_once: bool = False,
    chat_message: str | None = None,
    skip_api: bool = False,
) -> dict[str, Any]:
    """api 模式下改写讲解文字；任何问题都返回本地讲解。

    默认只对局外决策调用 API；战斗需 combat_api_once=True（点「局内怎么打」）。
    玩家主动发送的 chat_message 也会调用 API。
    """
    global _cooldown_until, _cooldown_reason
    cfg = load_config()
    if skip_api or str(cfg.get("mode") or "local").strip().lower() != "api":
        return attach_meta(panel, exp, frame)
    msg = str(chat_message or "").strip() or None
    if not should_use_api(exp, combat_api_once=combat_api_once, chat_message=msg, frame=frame):
        out = dict(panel)
        if is_combat_decision(exp, frame):
            note = str(
                (cfg.get("text") or {}).get("combat_local_note")
                or "局内使用本地预设（点「局内怎么打」才调用 API）。"
            )
            disc = str(out.get("disclaimer") or "")
            if note and note not in disc:
                out["disclaimer"] = (disc + " " + note).strip() if disc else note
        return attach_meta(out, exp, frame)
    name = "AI 接口"
    try:
        if cfg.get("_broken"):
            raise ApiError("config")
        provider = resolve(cfg)
        name = str(provider.get("name") or provider["id"])
        with _lock:
            cooling = time.monotonic() < _cooldown_until
        if cooling:
            return attach_meta(_fallback(panel, cfg, _cooldown_reason, name), exp, frame)
        key = find_api_key(cfg, provider)
        if not key and not provider.get("key_optional"):
            raise ApiError("no_key")
        facts = build_facts(exp, panel, frame)
        cache_key = None
        cached_out = None
        if _cache_enabled(cfg):
            try:
                system, user = build_prompts(cfg, facts, msg)
                cache_key = local_cache_key(cfg, provider, system, user)
                cached_out = local_cache_get(cache_key)
            except Exception:
                cache_key = None
        if cached_out is not None:
            out = cached_out
            note_local_hit(frame)
        else:
            out, usage = _call(cfg, provider, key, facts, chat_message=msg)
            note_api_usage(frame, usage)
        applied = _apply(panel, out, cfg, name, exp)
        if cached_out is None and cache_key is not None:
            # 只有能正常用上的回复才存；_apply 已经成功返回。
            local_cache_put(cache_key, out)
        if cached_out is not None:
            applied = dict(applied)
            applied["local_cache_hit"] = True
        if msg:
            # 把玩家原话也挂在面板上，方便对照
            applied = dict(applied)
            applied["chat_user"] = msg
            thoughts = list(applied.get("api_thoughts") or [])
            if thoughts:
                applied["chat_reply"] = thoughts[0]
        return attach_meta(applied, exp, frame)
    except ApiError as e:
        reason = e.reason
    except Exception:
        reason = "bad_response"
    if reason in ("timeout", "network", "rate"):
        cooldown = failure_cooldown(cfg)
        with _lock:
            _cooldown_reason = reason
            _cooldown_until = time.monotonic() + cooldown if cooldown > 0 else 0.0
    note_api_usage(frame, None)
    return attach_meta(_fallback(panel, cfg, reason, name), exp, frame)


_V58_RULES = (
    "看法换用我想、我觉得、我认为，勿反复说我私心。"
    "多只敌人时写出打哪一只：名字不同写怪物名，同名写第几只。"
    "升级说建议升级哪张并点出升级后效果；购买说建议买什么、能提升什么。"
    "仅一个操作时直接说要做什么；关底胜利收尾勿谈后续战或补牌。"
)


def _selectable_count(exp: Any) -> int:
    rec = getattr(exp, "recommended", None)
    n = 0
    for a in getattr(exp, "ranked", []) or []:
        if getattr(a, "banned", False) and a is not rec:
            continue
        n += 1
    return n


def _event_name(frame: Any) -> str:
    if frame is None:
        return ""
    try:
        from spire.schema import G  # type: ignore
    except Exception:
        return ""
    names = []
    for field in ("EVENT_ID", "ANCIENT_EVENT"):
        try:
            vid = int(frame.gvals[int(getattr(G, field))])
        except Exception:
            continue
        if vid <= 1:
            continue
        names.append(str(vid))
    return " ".join(names)


def _action_blob(a: Any) -> str:
    from . import reasons
    m = reasons.meta(a) if a is not None else {}
    parts = [
        str(getattr(a, "short", "") or ""),
        str(getattr(getattr(a, "label", None), "title", "") or ""),
        str(m.get("option_key") or ""),
        str(m.get("option_id") or ""),
    ]
    info = m.get("option_info") or {}
    if isinstance(info, dict):
        parts.append(str(info.get("title") or ""))
        parts.append(str(info.get("event") or ""))
    return " ".join(parts)


def _is_proceed_like(a: Any) -> bool:
    blob = _action_blob(a)
    short = str(getattr(a, "short", "") or "")
    verb = str(getattr(getattr(a, "label", None), "verb", "") or "")
    if verb == "PROCEED":
        return True
    core = _core(short) or short
    return core in ("继续", "继续往下", "下一步") or "继续" == core


def is_ending_dialogue(exp: Any, frame: Any = None) -> bool:
    """关底首领胜利后的建筑师对话或收尾。只根据选项和事件判断，不改推荐是哪一项。"""
    ranked = list(getattr(exp, "ranked", []) or [])
    blobs = [_action_blob(a) for a in ranked]
    text = " ".join(blobs)
    if "建筑师" in text or "THE_ARCHITECT" in text:
        return True
    if frame is not None:
        try:
            from spire.schema import G  # type: ignore
            for field in (G.EVENT_ID, G.ANCIENT_EVENT):
                if int(frame.gvals[int(field)]) == 56:
                    return True
        except Exception:
            pass
        try:
            from spire.schema import G, Kind, TerminalReason  # type: ignore
            if int(frame.gvals[int(G.KIND)]) == int(Kind.TERMINAL) and int(frame.gvals[int(G.TERMINAL_REASON)]) == int(TerminalReason.WIN):
                return True
        except Exception:
            pass
        # 刚打完 Boss 且只剩「继续」：只在后期关底附近才当收尾，避免第一章 Boss 后误说「后面没有新战斗」。
        # RoomType.Boss=5；若误用 MapPointType 则 Boss=9。
        try:
            from spire.schema import G  # type: ignore
            last = int(frame.gvals[int(G.LAST_WON_ROOM_TYPE)])
            act = int(frame.gvals[int(G.ACT_INDEX)])
            floor = int(frame.gvals[int(G.TOTAL_FLOOR)])
            if last in (5, 9) and ranked and all(_is_proceed_like(a) for a in ranked) and (act >= 2 or floor >= 40):
                return True
        except Exception:
            pass
    return False


def _upgrade_after(a: Any) -> str:
    from . import reasons
    from .effects import effect
    m = reasons.meta(a)
    key = m.get("card_key")
    if not key:
        return ""
    try:
        level = int(m.get("upgrade") or 0)
    except Exception:
        level = 0
    if level > 0:
        return ""
    data = effect(str(key))
    return str(data.get("upgrade_text") or "").strip()


def _api_option_label(a: Any, exp: Any) -> str:
    """发给 API 的选项名：少用「选择牌/选择」引导模型说「我选择」，不改推荐是哪一项。"""
    from . import reasons
    short = str(getattr(a, "short", "") or "")
    kind = str(getattr(exp, "kind", "") or "")
    try:
        sub = int(getattr(exp, "kind_sub", 0) or 0)
    except Exception:
        sub = 0
    title = _card_title(a) if reasons.is_card(a) else ""
    if kind == "CARD_SELECT" and sub in (6, 7) and title:
        return f"升级「{title}」"
    if kind == "SHOP" and (short.startswith("购买") or "购买" in short):
        return short
    cleaned = short
    for pre in ("选择牌", "选择选项", "确认选择", "选择"):
        if cleaned.startswith(pre):
            cleaned = cleaned[len(pre):].strip()
            break
    if not cleaned and title:
        return f"「{title}」"
    if cleaned.startswith("「") or not title:
        return cleaned or short
    return cleaned or short


def _annotate_choice_facts(facts: dict[str, Any], exp: Any, frame: Any, named_rows: dict[int, dict[str, Any]]) -> None:
    from . import reasons
    kind = str(getattr(exp, "kind", "") or "")
    try:
        sub = int(getattr(exp, "kind_sub", 0) or 0)
    except Exception:
        sub = 0
    count = _selectable_count(exp)
    facts["可选数量"] = count
    if count == 1:
        facts["可选情况"] = "当前只有一个能选的操作。讲解开头直接说这一步要做的事，不要强调只有一个选项。"
    if kind == "CARD_SELECT" and sub in (6, 7):
        facts["这次操作"] = "从牌里选出一张并升级"
        for a in getattr(exp, "ranked", []) or []:
            item = named_rows.get(a.row)
            if item is None:
                continue
            up = _upgrade_after(a)
            if up:
                item["升级后效果"] = up
    elif kind == "SHOP":
        rec = getattr(exp, "recommended", None)
        short = str(getattr(rec, "short", "") or "")
        if short.startswith("购买") or "购买" in short:
            facts["这次操作"] = "在商店购买"
    if is_ending_dialogue(exp, frame):
        facts["对局状态"] = "关底首领已经击败。这一步是胜利后的收尾，若选项是与建筑师对话，就按对话来说。后面没有新的战斗，也不再构筑卡组。"
    if kind == "COMBAT" or is_combat_decision(exp, frame):
        rec = getattr(exp, "recommended", None)
        if rec is not None and reasons.meta(rec).get("target_creature_row") is not None:
            pos = str(facts.get("要选的位置") or "")
            if pos:
                facts["推荐目标"] = pos


def _card_title(a: Any) -> str:
    label = getattr(a, "label", None)
    title = str(getattr(label, "title", "") or "")
    if title:
        return title
    short = str(getattr(a, "short", "") or "")
    if "「" in short and "」" in short:
        return short.split("「", 1)[1].split("」", 1)[0]
    return short


_ONLY_ONE = (
    "就这一条路",
    "没别的可点",
    "唯一能点的",
    "只有一个选项",
    "没什么可纠结",
    "唯一选项",
    "只有这一项",
    "没别的岔路",
    "没得选",
    "这事件本来就只有这一条路",
)


def _strip_only_one(text: str) -> str:
    """去掉「只有一个选项」类空话，保留同一句里的有用内容。"""
    t = str(text or "")
    if not any(p in t for p in _ONLY_ONE):
        return t
    for p in sorted(_ONLY_ONE, key=len, reverse=True):
        t = t.replace(p, "")
    t = re.sub(r"[，,]\s*[，,]", "，", t)
    t = re.sub(r"。\s*。", "。", t)
    t = re.sub(r"\s{2,}", " ", t)
    t = re.sub(r"^[，,。.！!？?\s]+", "", t)
    t = re.sub(r"[，,]\s*(?=[。！？]|$)", "", t)
    t = re.sub(r"(?<=[。！？])[，,\s]+", "", t)
    return t.strip("，, ")


def _future_fight(text: str) -> bool:
    t = str(text or "")
    keys = (
        "后面真刀真枪", "后面怎么打", "继续打", "补牌", "构筑", "后面只能靠",
        "进49层", "之后要稳", "后面的战斗", "后面遇到", "战未来",
        "后面要是", "补上就", "之后怎么", "后面再", "之后再打", "之后的战斗",
        "之后补", "继续构筑",
    )
    return any(k in t for k in keys)


def _ending_lines(exp: Any) -> tuple[str, list[str]]:
    rec = getattr(exp, "recommended", None)
    blob = _action_blob(rec) if rec is not None else ""
    if "建筑师" in blob or "THE_ARCHITECT" in blob:
        head = "继续和建筑师对话，把这段收尾聊完。"
    else:
        head = "继续往下，把胜利后的收尾走完。"
    why = [
        "关底首领已经击败，这里是胜利后的收尾，后面没有新的战斗。",
        "这一步顺着当前的对话或继续往下即可，不用再考虑补牌或之后怎么打。",
    ]
    return head, why


def _rewrite_api_thought_line(line: str, exp: Any) -> str:
    """把「我选择升级/买…」改成建议口吻，不改推荐是哪一项。"""
    from . import reasons
    t = str(line or "").strip()
    if not t:
        return t
    rec = getattr(exp, "recommended", None)
    title = _card_title(rec) if rec is not None and reasons.is_card(rec) else ""
    kind = str(getattr(exp, "kind", "") or "")
    try:
        sub = int(getattr(exp, "kind_sub", 0) or 0)
    except Exception:
        sub = 0

    # 我选择升级打击，因为…
    if t.startswith("我选择升级"):
        rest = t[len("我选择升级"):].strip()
        name = title
        if rest.startswith("「") and "」" in rest:
            name = rest[1:].split("」", 1)[0].strip() or name
            rest = rest.split("」", 1)[1].strip("，, ")
        else:
            # 我选择升级打击，因为…
            parts = re.split(r"[，,]", rest, maxsplit=1)
            name = (parts[0].strip().strip("「」\"") or name)
            rest = parts[1].strip() if len(parts) > 1 else ""
        if rest:
            if rest.startswith("因为"):
                return f"我觉得应该升级「{name}」，{rest}"
            return f"我觉得应该升级「{name}」，因为{rest}"
        up = _upgrade_after(rec) if rec is not None else ""
        if up:
            return f"我觉得应该升级「{name}」，升级后效果是：{up}"
        return f"我觉得应该升级「{name}」。"

    if t.startswith("我选择买") or t.rstrip("。") in ("我选择买这张牌", "我选择购买"):
        short = str(getattr(rec, "short", "") or "") if rec is not None else ""
        name = title
        if "「" in short and "」" in short:
            name = short.split("「", 1)[1].split("」", 1)[0]
        if name:
            return f"我觉得应该买「{name}」，对当前卡组更有帮助。"
        return "我觉得应该买这一项，对当前局面更有帮助。"

    if t.startswith("我选择") and kind == "CARD_SELECT" and sub in (6, 7):
        rest = t[len("我选择"):].strip()
        name = title
        if rest.startswith("「") and "」" in rest:
            name = rest[1:].split("」", 1)[0].strip() or name
            rest = rest.split("」", 1)[1].strip("，, ")
        else:
            parts = re.split(r"[，,]", rest, maxsplit=1)
            name = (parts[0].strip().strip("「」\"") or name)
            rest = parts[1].strip() if len(parts) > 1 else ""
        if rest:
            if rest.startswith("因为"):
                return f"我觉得应该升级「{name}」，{rest}"
            return f"我觉得应该升级「{name}」，因为{rest}"
        return f"我觉得应该升级「{name}」。"
    return t


def _soft_choice_words(text: str) -> str:
    """白字少用「选择「x」」起头。"""
    t = str(text or "")
    t = re.sub(r"^选择「", "「", t)
    t = t.replace("选择「继续」", "「继续」")
    return t


def _action_sentence(rec: Any) -> str:
    short = str(getattr(rec, "short", "") or "").strip()
    if short.startswith("选择「") and short.endswith("」"):
        short = short[len("选择"):]
    short = short.strip("。")
    if not short:
        return "按这一步继续。"
    return short + "。"


_SKIP_USEFUL = (
    "模型数据基本就定",
    "模型数据更看好它",
    "这一步的把握",
    "通关率",
    "另一个选项",
    "另一边",
    "接下来能去",
    "旁边还有",
    "没选的",
    "不可选",
    "没得挑",
    "没得选",
    "唯一",
    "只有一个",
    "只有这一条",
    "没别的",
)


def _first_sentence(text: str) -> str:
    t = str(text or "").strip()
    if not t:
        return ""
    for i, ch in enumerate(t):
        if ch in "。！？":
            return t[: i + 1]
    return t if t.endswith("。") else t + "。"


def _useful_single_line(panel: dict[str, Any], action: str) -> str:
    action_core = action.strip("。").strip("「」")
    for line in panel.get("why") or []:
        raw = _strip_only_one(str(line)).strip()
        if not raw:
            continue
        if any(k in raw for k in _SKIP_USEFUL):
            continue
        # 「走精英：和强大的敌人战斗…」只留冒号后面的有用说明，避免再重复这一步做什么。
        if "：" in raw:
            head, tail = raw.split("：", 1)
            if tail.strip() and len(head) <= 24:
                raw = tail.strip()
        sent = _first_sentence(raw)
        core = sent.strip("。")
        if not core or core == action_core or core.strip("「」") == action_core:
            continue
        if core in ("继续往下走，离开当前界面", "继续往下走", "这次要选一张牌"):
            continue
        if action_core and action_core in core and len(core) <= len(action_core) + 4:
            continue
        return sent
    return ""


def _shorten_forced_single_step(panel: dict[str, Any], exp: Any, frame: Any = None) -> dict[str, Any]:
    """唯一一条路或唯一一个选项：黄框只说这一步做什么，最多再留一句有用信息。"""
    if not is_forced_single_step(exp, frame):
        return panel
    rec = getattr(exp, "recommended", None)
    action = _action_sentence(rec)
    useful = _useful_single_line(panel, action)
    out = dict(panel)
    # 收尾时黄框只说这一步做什么。收尾说明留在白字里，不把「后面没有新的战斗」拼进推荐句。
    if is_ending_dialogue(exp, frame):
        out["recommendation"] = action
        if isinstance(out.get("api_thoughts"), list):
            out["api_thoughts"] = [useful] if useful else []
        return out
    out["recommendation"] = action if not useful else action + useful
    out["why"] = [useful] if useful else [action]
    if isinstance(out.get("api_thoughts"), list):
        # 玩家主动提问时仍可能走到 API。想法也收成同一句有用信息，不再展开比较和后续路线。
        out["api_thoughts"] = [useful] if useful else []
    if out.get("chat_reply"):
        out["chat_reply"] = useful or action
    return out


def _polish_panel(panel: dict[str, Any], exp: Any, frame: Any = None) -> dict[str, Any]:
    """只改讲解怎么说，不改推荐的是哪一项。"""
    from . import reasons
    out = dict(panel)
    kind = str(getattr(exp, "kind", "") or "")
    try:
        sub = int(getattr(exp, "kind_sub", 0) or 0)
    except Exception:
        sub = 0
    rec = getattr(exp, "recommended", None)
    api = bool(out.get("api_result"))

    if is_ending_dialogue(exp, frame):
        _head, why = _ending_lines(exp)
        # 保留原来的推荐文字，不改写成收尾套话；推荐是哪一项也不能变。
        if api and isinstance(out.get("api_thoughts"), list):
            cleaned = []
            for line in out.get("api_thoughts") or []:
                line2 = _strip_only_one(str(line))
                if not line2 or _future_fight(line2):
                    continue
                cleaned.append(line2)
            out["api_thoughts"] = cleaned or why
        # 白字按收尾说，避免还在谈后面怎么打。
        out["why"] = why
        return _shorten_forced_single_step(out, exp, frame)

    # 升级：本地黄条不要写成「选择牌」。API 黄条若只说选择，也改成建议升级。
    if kind == "CARD_SELECT" and sub in (6, 7) and rec is not None and reasons.is_card(rec):
        title = _card_title(rec)
        text = str(out.get("recommendation") or "")
        verb = str(getattr(getattr(rec, "label", None), "verb", "") or "")
        if verb == "CONFIRM_SELECTION" or "确认" in text:
            pass
        elif title and ("升级" not in text or text.startswith("我选择") or "选择牌" in text or re.search(r"选择「", text)):
            out["recommendation"] = f"建议升级「{title}」。"
        why = []
        for line in out.get("why") or []:
            line = str(line)
            if "这里说明的是它当前的牌面" in line or "升级后的效果以资料中收录的升级文本为准" in line or "升级后具体变成什么样" in line:
                up = _upgrade_after(rec)
                if up:
                    line = f"升级后，「{title}」的效果是：{up}"
                    if not line.endswith("。"):
                        line += "。"
                else:
                    line = f"升级会改变「{title}」之后的效果，资料里没有单独收录升级后的文本。"
            why.append(_soft_choice_words(line))
        out["why"] = why

    # 商店：黄条改成建议购买；白字不要用「选择」开头。
    if kind == "SHOP":
        why = []
        for line in out.get("why") or []:
            line = _soft_choice_words(str(line))
            if line.startswith("选择「"):
                line = "建议购买" + line[len("选择"):]
            why.append(line)
        out["why"] = why
    if kind == "SHOP" and rec is not None:
        short = str(getattr(rec, "short", "") or "")
        text = str(out.get("recommendation") or "")
        title = _card_title(rec)
        if short.startswith("购买") or "购买" in short:
            if title and (
                "建议购买" not in text
                or "是更优的选择" in text
                or text.startswith("我选择")
                or "模型数据显示" in text
            ):
                out["recommendation"] = f"建议购买「{title}」。"

    # API 想法：改写「我选择…」
    if api and isinstance(out.get("api_thoughts"), list):
        out["api_thoughts"] = [
            _rewrite_api_thought_line(str(x), exp) for x in out["api_thoughts"] if str(x).strip()
        ]

    # 通用白字：去掉生硬的「选择「」」起头
    if isinstance(out.get("why"), list):
        out["why"] = [_soft_choice_words(str(x)) for x in out["why"]]

    # 商店黄条：把「模型数据显示，购买…是更优的选择」改成建议购买（不改选项）。
    # 地图/事件等其它黄条保持原来的「模型数据显示…」句式，避免大面积改口径。

    if _selectable_count(exp) == 1:
        text = _strip_only_one(str(out.get("recommendation") or ""))
        if not text:
            local = str(panel.get("recommendation") or "")
            text = _strip_only_one(local) or local
        out["recommendation"] = text
        if api and isinstance(out.get("api_thoughts"), list):
            cleaned = []
            for line in out["api_thoughts"]:
                line2 = _strip_only_one(str(line))
                if line2:
                    cleaned.append(line2)
            out["api_thoughts"] = cleaned
        if isinstance(out.get("why"), list):
            cleaned = []
            for line in out["why"]:
                line2 = _strip_only_one(str(line))
                if line2:
                    cleaned.append(line2)
            out["why"] = cleaned
    return _shorten_forced_single_step(out, exp, frame)


def analyze_review(review: dict[str, Any]) -> dict[str, Any]:
    """v6.0.0 赛后复盘：只在玩家点击「让 API 分析」后调用。只发这局的摘要数据，不发密钥以外的任何本地文件。"""
    cfg = load_config()
    text = cfg.get("text") or {}
    out: dict[str, Any] = {"api_lines": [], "token_line": ""}
    try:
        from .run_review import res as _rr
        rtext = _rr().t
    except Exception:
        rtext = {}
    if str(cfg.get("mode") or "local").strip().lower() != "api":
        out["api_lines"] = [str(rtext.get("api_local_mode") or text.get("coop_api_local_mode") or "当前是本地模式，没有调用接口。")]
        return out
    try:
        if cfg.get("_broken"):
            raise ApiError("config")
        provider = resolve(cfg)
        key = find_api_key(cfg, provider)
        if not key and not provider.get("key_optional"):
            raise ApiError("no_key")
        facts = {
            "局面": "赛后复盘",
            "结果": review.get("title"),
            "数据": review.get("facts") or {},
            "要求": [
                "用简洁中文指出这局最关键的 2～4 个转折点（输在哪或赢在哪）",
                "给出下局可以直接照做的建议",
                "不要建议删除永恒牌，不要输出无法删除",
                "不要逐条复述数据",
            ],
        }
        system, user = build_prompts(cfg, facts, None)
        system = system + "\n这是赛后复盘。请只输出 analysis 字符串数组，每条不超过60字。"
        parsed, usage = _call_prepared(cfg, provider, key, system, user)
        try:
            note_api_usage(None, usage)
        except Exception:
            pass
        lines = parsed.get("analysis") or parsed.get("why") or []
        if isinstance(lines, str):
            lines = [lines]
        cleaned = [x for x in (_clean(l, 90) for l in lines if l) if x and "无法删除" not in x]
        if not cleaned:
            raise ApiError("bad_response")
        out["api_lines"] = cleaned
        try:
            out["token_line"] = token_line()
        except Exception:
            pass
        return out
    except Exception:
        out["api_lines"] = [str(rtext.get("api_failed") or "这次没有完成接口分析。")]
        return out
