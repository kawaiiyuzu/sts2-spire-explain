# -*- coding: utf-8 -*-
"""从局面帧读取战斗内怪物血量与意图。只返回真实读到的字段，不编造。"""
from __future__ import annotations

from typing import Any

from .data_loader import load_zh_monsters


def _intent_zh(name: str) -> str:
    table = (load_zh_monsters().get("intents") or {})
    return str(table.get(name) or table.get(name.upper()) or name)


def _monster_zh(key: str) -> str:
    table = (load_zh_monsters().get("monsters") or {})
    return str(table.get(key) or "")


def read_combat(frame: Any, resources: Any = None) -> dict[str, Any]:
    """返回战斗摘要。非战斗或读不到时 fields 为空列表。"""
    out: dict[str, Any] = {
        "in_combat": False,
        "round": None,
        "player": {},
        "enemies": [],
        "available_fields": [],
        "missing_fields": [],
    }
    try:
        from spire.schema import (  # type: ignore
            CreatureCol,
            CreatureKind,
            G,
            IntentCol,
            SeatCol,
            Table,
        )
    except Exception:
        out["missing_fields"] = ["schema"]
        return out

    try:
        g = frame.gvals
        in_combat = bool(int(g[int(G.IN_COMBAT)]))
        out["in_combat"] = in_combat
        if in_combat:
            out["available_fields"].append("in_combat")
            out["round"] = int(g[int(G.COMBAT_ROUND)])
            out["available_fields"].append("round")
    except Exception:
        out["missing_fields"].append("global")

    # 玩家座位血量/格挡
    try:
        seats = frame.table(int(Table.SEATS))
        if seats is not None and len(seats) > 0:
            s0 = seats[0]
            player = {
                "hp": int(s0[int(SeatCol.HP)]),
                "max_hp": int(s0[int(SeatCol.MAX_HP)]),
                "block": int(s0[int(SeatCol.BLOCK)]) if hasattr(SeatCol, "BLOCK") else None,
                "energy": int(s0[int(SeatCol.ENERGY)]) if hasattr(SeatCol, "ENERGY") else None,
            }
            out["player"] = {k: v for k, v in player.items() if v is not None}
            out["available_fields"].extend([f"player.{k}" for k in out["player"]])
    except Exception:
        out["missing_fields"].append("player")

    try:
        creatures = frame.table(int(Table.CREATURES))
        intents = frame.table(int(Table.INTENTS))
    except Exception:
        out["missing_fields"].append("creatures")
        return out

    if creatures is None:
        out["missing_fields"].append("creatures")
        return out
    out["available_fields"].append("creatures")

    intent_rows = intents if intents is not None else []
    if intents is not None:
        out["available_fields"].append("intents")
    else:
        out["missing_fields"].append("intents")

    enemies: list[dict[str, Any]] = []
    for row_i, crow in enumerate(creatures):
        try:
            kind = int(crow[int(CreatureCol.KIND)])
            if kind != int(CreatureKind.ENEMY):
                continue
            alive = int(crow[int(CreatureCol.ALIVE)])
            if alive == 0:
                continue
            model_id = int(crow[int(CreatureCol.MODEL_ID)])
            key = ""
            title = ""
            if resources is not None:
                try:
                    key = str(resources.enum_name("monster", model_id))
                except Exception:
                    key = ""
            if key and not key.startswith("monster#") and not key.startswith("<"):
                title = _monster_zh(key) or ""
            hp = int(crow[int(CreatureCol.HP)])
            max_hp = int(crow[int(CreatureCol.MAX_HP)])
            block = int(crow[int(CreatureCol.BLOCK)])
            off = int(crow[int(CreatureCol.INTENT_OFF)])
            cnt = int(crow[int(CreatureCol.INTENT_CNT)])
            intent_list: list[dict[str, Any]] = []
            total_dmg = 0
            has_dmg = False
            for j in range(max(0, cnt)):
                idx = off + j
                if intents is None or idx < 0 or idx >= len(intent_rows):
                    continue
                irow = intent_rows[idx]
                try:
                    it_id = int(irow[int(IntentCol.INTENT_TYPE)])
                    it_name = ""
                    if resources is not None:
                        it_name = str(resources.enum_name("enum:IntentType", it_id))
                    hits = int(irow[int(IntentCol.HITS)])
                    dmg = int(irow[int(IntentCol.DMG_SEAT0)])
                    item = {
                        "type": it_name,
                        "type_zh": _intent_zh(it_name) if it_name else "",
                        "hits": hits if hits > 0 else None,
                        "damage": dmg if dmg > 0 else None,
                    }
                    if dmg > 0:
                        has_dmg = True
                        total_dmg += dmg * max(1, hits if hits > 0 else 1)
                    intent_list.append({k: v for k, v in item.items() if v not in (None, "")})
                except Exception:
                    continue
            enemy = {
                "row": row_i,
                "pos": int(crow[int(CreatureCol.POS)]),
                "key": key or None,
                "name": title or None,
                "hp": hp,
                "max_hp": max_hp,
                "block": block,
                "intents": intent_list,
                "intent_damage_total": total_dmg if has_dmg else None,
            }
            enemies.append({k: v for k, v in enemy.items() if v not in (None, [], "")})
        except Exception:
            continue

    out["enemies"] = enemies
    if enemies:
        out["available_fields"].append("enemy.hp")
        if any(e.get("intents") for e in enemies):
            out["available_fields"].append("enemy.intents")
        if any(e.get("intent_damage_total") is not None for e in enemies):
            out["available_fields"].append("enemy.intent_damage")
        if any(e.get("name") for e in enemies):
            out["available_fields"].append("enemy.name")
        else:
            out["missing_fields"].append("enemy.name")
    return out


def enemy_label(enemy: dict[str, Any], index: int, total: int) -> str:
    name = enemy.get("name")
    if name:
        return str(name)
    if total <= 1:
        return "这只敌人"
    return f"第{index}只敌人"


def index_among_same_name(enemies: list[dict], target_row: int) -> tuple[int | None, int, str]:
    """在同显示名敌人中，按 POS 升序返回 (1-based index, group_size, name)。分不出则 index=None。"""
    target = next((e for e in enemies if e.get("row") == target_row), None)
    if target is None:
        return None, 0, ""
    name = str(target.get("name") or target.get("key") or "")
    if not name:
        # 无名称时，用 key；仍无则无法同名分组
        return None, 0, ""
    group = [e for e in enemies if str(e.get("name") or e.get("key") or "") == name]
    group.sort(key=lambda e: (int(e.get("pos") if e.get("pos") is not None else 10_000), int(e.get("row") or 0)))
    for i, e in enumerate(group, 1):
        if e.get("row") == target_row:
            return i, len(group), name
    return None, len(group), name


def numbered_label(enemies: list[dict], enemy: dict[str, Any], index: int, total: int) -> str:
    """血量/意图一览里的称呼：同名多只时写成「第N只名字」，N 按场面敌人排列（POS 升序）。"""
    idx, group, name = index_among_same_name(enemies, enemy.get("row"))
    if idx is not None and group >= 2 and name:
        return f"第{idx}只{name}"
    return enemy_label(enemy, index, total)


def target_phrase(enemies: list[dict], target_row: int, persona: dict | None = None) -> str | None:
    """官方目标指向某只敌人时的称呼。同名多只带第几只；单只只写名字。"""
    from .persona import fmt, get_local_persona
    p = persona or get_local_persona()
    target = next((e for e in enemies if e.get("row") == target_row), None)
    if target is None:
        return None
    idx, total, name = index_among_same_name(enemies, target_row)
    label = name or enemy_label(target, 1, max(1, len(enemies)))
    if idx is not None and total >= 2:
        return fmt(p.get("same_monster_target") or "第{index}只{name}", index=idx, name=label)
    return label
