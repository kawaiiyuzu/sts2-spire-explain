# -*- coding: utf-8 -*-
"""讲解语气：只影响 API 黄条和聊天回复。本地白字和本地卡组评估固定使用默认平实说法。

语气只在游戏外修改：persona.json 的 active，或「切换讲解性格.bat」。

优先级：
1. persona.json 的 active；
2. ai_explain.json 的 persona 字段（可留空）；
3. default。

不再用 panel_layout.json 里的 persona 盖过游戏外选择。
自定义人格提示词：
- 优先读模组目录下的 custom_persona.txt（整文件就是提示词）；
- 否则读 persona.json 的 custom_api_style 字段；
- 都为空时，用当前性格自带的 api_style_block。
每次请求都会重新读取文件，所以改完后下一次新的讲解会用新语气。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .data_loader import data_dir

DEFAULT_ID = "default"

_cache: tuple[int, dict[str, Any]] | None = None


def _roots() -> list[Path]:
    """可能放配置的目录：安装后的模组根目录，以及源码目录。"""
    roots = []
    base = data_dir().parents[2]
    roots.append(base)
    return roots


def _locate(name: str) -> Path | None:
    for root in _roots():
        if (root / name).is_file():
            return root / name
    p = data_dir() / name
    return p if p.is_file() else None


def load_persona_file() -> dict[str, Any]:
    global _cache
    p = _locate("persona.json")
    if p is None:
        return {"active": DEFAULT_ID, "personas": {}}
    stamp = p.stat().st_mtime_ns
    if _cache is None or _cache[0] != stamp:
        _cache = (stamp, json.loads(p.read_text(encoding="utf-8-sig")))
    return _cache[1]


def _read(p: Path | None) -> dict[str, Any]:
    if p is None:
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _override_id() -> str | None:
    """ai_explain.json 的 persona 字段（游戏外设置）。"""
    raw = str(_read(_locate("ai_explain.json")).get("persona") or "").strip()
    return raw or None


def custom_api_style() -> str:
    """用户自定义的人格提示词；有则盖过当前性格自带的 api_style_block。"""
    txt = _locate("custom_persona.txt")
    if txt is not None:
        try:
            raw = txt.read_text(encoding="utf-8-sig").strip()
            if raw:
                return raw
        except Exception:
            pass
    data = load_persona_file()
    return str(data.get("custom_api_style") or "").strip()


def list_personas() -> list[dict[str, str]]:
    data = load_persona_file()
    out = []
    for pid, p in (data.get("personas") or {}).items():
        if not isinstance(p, dict):
            continue
        out.append({
            "id": str(p.get("id") or pid),
            "name": str(p.get("name") or pid),
            "short": str(p.get("short") or ""),
        })
    return out


def active_id() -> str:
    data = load_persona_file()
    personas = data.get("personas") or {}
    for candidate in (str(data.get("active") or "").strip(), _override_id()):
        if candidate and candidate in personas:
            return candidate
    if DEFAULT_ID in personas:
        return DEFAULT_ID
    return next(iter(personas), DEFAULT_ID)


def get_local_persona() -> dict[str, Any]:
    """本地预设专用：始终使用默认平实说法，不受 active 和自定义人格影响。"""
    return get_persona(DEFAULT_ID, apply_custom=False)


def _read_text_file(name: str) -> str | None:
    p = _locate(name)
    if p is None:
        return None
    try:
        return p.read_text(encoding="utf-8-sig").strip()
    except Exception:
        return None


def provider_api_style(provider: str | None) -> str | None:
    """按厂商读取可替换的人格提示词。没有配置时返回 None，交给原来的语气。

    persona.json 的 provider_personas 例如：
    {"deepseek": {"file": "custom_persona_deepseek.txt", "persona_id": "blue_fat_fish"}}
    文件存在且有内容时用文件；文件存在但是空的，表示这个厂商不使用专属人格；
    文件不存在时用 persona_id 对应的 api_style_block。
    """
    pid = str(provider or "").strip().lower()
    if not pid:
        return None
    data = load_persona_file()
    mapping = data.get("provider_personas") or {}
    if not isinstance(mapping, dict) or pid not in mapping:
        return None
    spec = mapping.get(pid)
    if isinstance(spec, str):
        spec = {"persona_id": spec}
    if not isinstance(spec, dict):
        return None
    fname = str(spec.get("file") or "").strip()
    if fname:
        raw = _read_text_file(fname)
        if raw is not None:
            return raw or None
    persona_id = str(spec.get("persona_id") or "").strip()
    personas = data.get("personas") or {}
    if persona_id and isinstance(personas.get(persona_id), dict):
        block = personas[persona_id]
        style = str(block.get("api_style_block") or block.get("style") or "").strip()
        return style or None
    inline = str(spec.get("style") or "").strip()
    return inline or None


def get_persona(pid: str | None = None, apply_custom: bool = True) -> dict[str, Any]:
    data = load_persona_file()
    personas = data.get("personas") or {}
    key = pid or active_id()
    p = personas.get(key) or personas.get(DEFAULT_ID) or {}
    if not isinstance(p, dict):
        p = {}
    out = dict(p)
    out.setdefault("id", key)
    out.setdefault("name", key)
    out.setdefault("recommend_prefix", "选择")
    out.setdefault("map_prefix", "走")
    out.setdefault("combat_prefix", "")
    out.setdefault("high_damage_note", "这回合对方伤害偏高，")
    out.setdefault("attack_focus", "模型数据推荐进攻，按推荐打。")
    out.setdefault("block_focus", "模型数据推荐先防御，按推荐防住。")
    out.setdefault("same_type_rooms", "从左往右数第 {index} 个房间（{room}）")
    out.setdefault("room_with_index", "从左往右第 {index} 个是{room}")
    out.setdefault("deck_lead_in", "")
    out.setdefault("api_style_block", "")
    out.setdefault("style", "")
    custom = custom_api_style() if apply_custom else ""
    if custom:
        out["api_style_block"] = custom
        out["style"] = custom
        out["custom"] = True
    else:
        out["custom"] = False
    return out


def fmt(template: str, **kwargs: Any) -> str:
    try:
        return str(template).format(**kwargs)
    except Exception:
        return str(template)
