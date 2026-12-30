# -*- coding: utf-8 -*-
"""加载可替换数据文件（中文对照、讲解阈值）。"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_DATA_DIR = Path(__file__).resolve().parent / "data"


def data_dir() -> Path:
    return _DATA_DIR


def _read_json(name: str) -> dict[str, Any]:
    path = _DATA_DIR / name
    if not path.is_file():
        raise FileNotFoundError(f"缺少数据文件: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=4)
def load_zh_labels() -> dict[str, Any]:
    return _read_json("zh_labels.json")


@lru_cache(maxsize=4)
def load_zh_cards() -> dict[str, Any]:
    """中文卡名/药水名对照（可替换）。文件缺失时返回空表，显示为「未收录中文名」。"""
    try:
        return _read_json("zh_cards.json")
    except Exception:
        return {"cards": {}, "potions": {}}


@lru_cache(maxsize=4)
def load_explain_rules() -> dict[str, Any]:
    return _read_json("explain_rules.json")


@lru_cache(maxsize=4)
def load_zh_monsters() -> dict[str, Any]:
    """怪物/意图中文名（可替换）。缺失时讲解用通用称呼，不编造。"""
    try:
        return _read_json("zh_monsters.json")
    except Exception:
        return {"monsters": {}, "intents": {}}


@lru_cache(maxsize=4)
def load_card_effects() -> dict[str, Any]:
    """卡牌效果与路线说明（可替换）。文件缺失时讲解只省略效果部分。"""
    try:
        return _read_json("card_effects.json")
    except Exception:
        return {"cards": {}, "routes": {}}


def reload_data() -> None:
    """补丁替换 JSON 后可调用，清缓存。"""
    load_zh_labels.cache_clear()
    load_explain_rules.cache_clear()
    load_zh_cards.cache_clear()
    load_card_effects.cache_clear()
    load_zh_monsters.cache_clear()
    from .options import load_options
    load_options.cache_clear()


def verb_zh(name: str) -> str:
    return str(load_zh_labels().get("verb", {}).get(name, name))


def map_point_zh(name: str) -> str:
    return str(load_zh_labels().get("map_point", {}).get(name, name))


def card_type_zh(name: str) -> str:
    return str(load_zh_labels().get("card_type", {}).get(name, name))


def kind_zh_name(name: str) -> str:
    return str(load_zh_labels().get("kind", {}).get(name, name))


def card_zh_name(key: str) -> str | None:
    name = load_zh_cards().get("cards", {}).get(key)
    return str(name) if name else None


def potion_zh_name(key: str) -> str | None:
    name = load_zh_cards().get("potions", {}).get(key)
    return str(name) if name else None


def missing_zh_label(key: str) -> str:
    fmt = str(load_zh_cards().get("meta", {}).get("missing_label") or "未收录中文名（{key}）")
    return fmt.replace("{key}", str(key))
