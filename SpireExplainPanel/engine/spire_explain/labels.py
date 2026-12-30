# -*- coding: utf-8 -*-
"""把动作行（action row）翻译成可读标签。中文名来自 data/zh_labels.json。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .data_loader import card_type_zh, card_zh_name, kind_zh_name, map_point_zh, missing_zh_label, potion_zh_name, verb_zh

try:
    from spire.schema import (  # type: ignore
        ActionCol,
        CardCol,
        G,
        Kind,
        MapNodeCol,
        OptionCol,
        OptionKind,
        Table,
        Verb,
        Zone,
    )
except Exception:  # pragma: no cover
    ActionCol = CardCol = G = Kind = MapNodeCol = OptionCol = OptionKind = Table = Verb = Zone = None  # type: ignore


@dataclass
class ActionLabel:
    row: int
    verb: str
    verb_zh: str
    title: str
    detail: str
    short: str
    meta: dict[str, Any]


@dataclass
class LabelResources:
    vocab: Any
    catalog: Any | None
    localization: Mapping[str, Any] | None = None
    removal_ratings: Mapping[str, float] | None = None

    def card_key(self, card_id: int) -> str:
        try:
            return str(self.vocab.name("card", int(card_id)))
        except Exception:
            return f"CARD#{card_id}"

    def card_title(self, card_id: int, upgrade: int = 0) -> str:
        """中文卡名：优先 data/zh_cards.json；没有时不退回英文名。"""
        key = self.card_key(card_id)
        if key.startswith("<"):
            return key
        pretty = card_zh_name(key) or _unknown_item("card", key)
        if upgrade and upgrade > 0:
            pretty = f"{pretty}+{upgrade}" if upgrade > 1 else f"{pretty}+"
        return pretty

    def card_rating(self, card_id: int) -> float | None:
        key = self.card_key(card_id)
        if self.removal_ratings and key in self.removal_ratings:
            try:
                return float(self.removal_ratings[key])
            except Exception:
                return None
        return None

    def card_is_basic(self, card_id: int, upgrade: int = 0) -> bool:
        if self.catalog is None:
            return False
        try:
            rec = self.catalog.entry("card", int(card_id), int(upgrade))
        except Exception:
            return False
        return bool(rec and rec.get("is_basic_strike_or_defend"))

    def card_type(self, card_id: int, upgrade: int = 0) -> str | None:
        if self.catalog is None:
            return None
        try:
            rec = self.catalog.entry("card", int(card_id), int(upgrade))
        except Exception:
            return None
        if not rec:
            return None
        return str(rec.get("type") or "") or None

    def enum_name(self, cat: str, idx: int) -> str:
        try:
            return str(self.vocab.name(cat, int(idx)))
        except Exception:
            return f"{cat}#{idx}"

    def map_point_label(self, point_type_id: int) -> str:
        name = self.enum_name("enum:MapPointType", point_type_id)
        return map_point_zh(name)


def load_localization(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def load_removal_ratings_map(path: Path | None) -> dict[str, float] | None:
    if path is None or not path.is_file():
        return None
    obj = json.loads(path.read_text(encoding="utf-8"))
    ratings = obj.get("ratings")
    if not isinstance(ratings, dict):
        return None
    out: dict[str, float] = {}
    for k, v in ratings.items():
        try:
            out[str(k)] = float(v)
        except Exception:
            continue
    return out


def find_localization(vocab_path: Path | None) -> Path | None:
    cands: list[Path] = []
    if vocab_path is not None:
        cands.append(vocab_path.parent / "fair-localization-eng.json")
        cands.append(vocab_path.parent.parent / "fair-localization-eng.json")
    for p in cands:
        if p.is_file():
            return p
    return None


def _tbl(frame: Any, tid: int):
    try:
        return frame.table(tid)
    except Exception:
        return None


def label_actions(frame: Any, resources: LabelResources) -> list[ActionLabel]:
    """根据 OBS frame 的 ACTIONS 表，给每一行动作起名。"""
    if Table is None or Verb is None:
        raise RuntimeError("spire.schema 不可用，无法解析动作标签")

    acts = _tbl(frame, int(Table.ACTIONS))
    if acts is None or len(acts) == 0:
        return []

    cards = _tbl(frame, int(Table.CARDS))
    creatures = _tbl(frame, int(Table.CREATURES))
    nodes = _tbl(frame, int(Table.MAP_NODES))
    options = _tbl(frame, int(Table.OPTIONS))
    potions = _tbl(frame, int(Table.POTIONS))

    n = int(getattr(frame, "n_actions", len(acts)))
    n = min(n, len(acts))
    out: list[ActionLabel] = []

    for row in range(n):
        a = acts[row]
        verb_i = int(a[int(ActionCol.VERB)])
        try:
            verb = Verb(verb_i).name
        except Exception:
            verb = f"VERB_{verb_i}"
        vzh = verb_zh(verb)
        src_t = int(a[int(ActionCol.SRC_TABLE)])
        src_r = int(a[int(ActionCol.SRC_ROW)])
        tgt = int(a[int(ActionCol.TGT_ROW)])
        meta: dict[str, Any] = {"verb": verb, "src_table": src_t, "src_row": src_r, "tgt_row": tgt}

        title = vzh
        detail = ""
        short = vzh

        if verb in ("PLAY_CARD", "SELECT_CARD", "PICK_OFFER_CARD") and cards is not None and 0 <= src_r < len(cards):
            crow = cards[src_r]
            cid = int(crow[int(CardCol.CARD_ID)])
            up = int(crow[int(CardCol.UPGRADE_LEVEL)])
            ctitle = resources.card_title(cid, up)
            ctype = resources.card_type(cid, up)
            meta.update({"card_id": cid, "upgrade": up, "card_key": resources.card_key(cid), "card_type": ctype})
            title = ctitle
            type_label = card_type_zh(ctype or "None") if ctype else ""
            cost = int(crow[int(CardCol.ENERGY_COST)])
            try:
                cost_flags = int(crow[int(CardCol.COST_FLAGS)])
            except Exception:
                cost_flags = 0
            costs_x = bool(cost_flags & 1)
            meta.update(
                {
                    "cost": cost,
                    "costs_x": costs_x,
                    "removal_rating": resources.card_rating(cid),
                    "is_basic": resources.card_is_basic(cid, up),
                }
            )
            cost_label = "X费" if costs_x else f"{cost}费"
            detail = f"{type_label}·{cost_label}" if type_label else cost_label
            short = f"{vzh}「{ctitle}」"

            # 指向敌人时记下目标行，供讲解写「第几只」；不改官方推荐本身。
            if verb == "PLAY_CARD" and tgt >= 0 and creatures is not None and 0 <= tgt < len(creatures):
                try:
                    from spire.schema import CreatureCol, CreatureKind  # type: ignore
                    crow_t = creatures[tgt]
                    if int(crow_t[int(CreatureCol.KIND)]) == int(CreatureKind.ENEMY):
                        mid = int(crow_t[int(CreatureCol.MODEL_ID)])
                        pos = int(crow_t[int(CreatureCol.POS)])
                        mkey = resources.enum_name("monster", mid)
                        from .data_loader import load_zh_monsters
                        mzh = (load_zh_monsters().get("monsters") or {}).get(mkey) or ""
                        meta.update({
                            "target_creature_row": tgt,
                            "target_monster_key": mkey,
                            "target_monster_zh": mzh,
                            "target_pos": pos,
                        })
                        # short 先保留卡名；第几只由 reasons/combat 按同名组计算后拼接，避免这里看不到整场敌人。
                except Exception:
                    pass

        elif verb == "TRAVEL" and nodes is not None and 0 <= src_r < len(nodes):
            nrow = nodes[src_r]
            pt = int(nrow[int(MapNodeCol.POINT_TYPE)])
            r = int(nrow[int(MapNodeCol.ROW)])
            c = int(nrow[int(MapNodeCol.COL)])
            pt_name = resources.enum_name("enum:MapPointType", pt)
            pt_label = map_point_zh(pt_name)
            meta.update({"point_type": pt_name, "map_row": r, "map_col": c})
            title = pt_label
            detail = f"地图 ({r},{c})"
            short = f"前往{pt_label}"

        elif verb == "CHOOSE_OPTION" and options is not None and 0 <= src_r < len(options):
            orow = options[src_r]
            kind_i = int(orow[int(OptionCol.KIND)])
            key_id = int(orow[int(OptionCol.KEY_ID)])
            try:
                okind = OptionKind(kind_i).name
            except Exception:
                okind = f"OPT_{kind_i}"
            key_name = str(key_id)
            cat = None
            try:
                from spire.schema import OPTION_KEY_VOCAB  # type: ignore

                cat = OPTION_KEY_VOCAB.get(OptionKind(kind_i))
            except Exception:
                cat = None
            if cat:
                try:
                    key_name = resources.enum_name(cat, key_id)
                except Exception:
                    pass
            ref_t = int(orow[int(OptionCol.REF_TABLE)])
            ref_r = int(orow[int(OptionCol.REF_ROW)])
            if ref_t == int(Table.CARDS) and cards is not None and 0 <= ref_r < len(cards):
                crow = cards[ref_r]
                cid = int(crow[int(CardCol.CARD_ID)])
                up = int(crow[int(CardCol.UPGRADE_LEVEL)])
                ctitle = resources.card_title(cid, up)
                ctype = resources.card_type(cid, up)
                try:
                    cost_flags = int(crow[int(CardCol.COST_FLAGS)])
                except Exception:
                    cost_flags = 0
                meta.update(
                    {
                        "option_kind": okind,
                        "option_key": key_name,
                        "card_id": cid,
                        "card_key": resources.card_key(cid),
                        "card_type": ctype,
                        "upgrade": up,
                        "cost": int(crow[int(CardCol.ENERGY_COST)]),
                        "costs_x": bool(cost_flags & 1),
                        "removal_rating": resources.card_rating(cid),
                        "is_basic": resources.card_is_basic(cid, up),
                    }
                )
                title = ctitle
                detail = vzh
                short = f"选择「{ctitle}」"
                meta["option_id"] = f"{okind}:{key_name}"
                if okind == "SHOP_ENTRY":
                    from .options import resolve
                    info = resolve(frame, src_r, resources, okind, key_name)
                    short = info["short"]
                    meta["option_info"] = info
            else:
                meta.update({"option_kind": okind, "option_key": key_name})
                from .options import load_options, resolve

                meta["option_id"] = f"{okind}:{key_name}"
                detail = vzh
                if load_options():
                    info = resolve(frame, src_r, resources, okind, key_name)
                    meta["option_info"] = info
                    title = info["title"]
                    short = info["short"]
                else:
                    title = _option_title_zh(okind, key_name)
                    from .data_loader import load_zh_labels
                    if okind in (load_zh_labels().get("option_direct") or []):
                        short = title
                    else:
                        short = f"选择「{title}」"

        elif verb in ("USE_POTION", "DISCARD_POTION") and potions is not None and 0 <= src_r < len(potions):
            try:
                from spire.schema import PotionCol  # type: ignore

                pid = int(potions[src_r][int(PotionCol.POTION_ID)])
            except Exception:
                pid = int(potions[src_r][2]) if potions.shape[1] > 2 else 0
            try:
                pname = resources.enum_name("potion", pid)
            except Exception:
                pname = f"POTION#{pid}"
            from .options import load_options
            title = potion_zh_name(pname) or ((load_options().get("potion") or {}).get(pname) or {}).get("name") or _unknown_item("potion", pname)
            meta.update({"potion_id": pid, "potion_key": pname})
            detail = vzh
            short = f"{vzh}「{title}」"

        elif verb == "SKIP":
            title = verb_zh("SKIP")
            detail = "不选当前提供的内容"
            short = title

        elif verb == "END_TURN":
            title = verb_zh("END_TURN")
            short = title

        elif verb == "PROCEED":
            title = verb_zh("PROCEED")
            short = title

        else:
            short = vzh
            title = vzh

        out.append(
            ActionLabel(
                row=row,
                verb=verb,
                verb_zh=vzh,
                title=title,
                detail=detail,
                short=short,
                meta=meta,
            )
        )
    return out


def _option_title_zh(okind: str, key_name: str) -> str:
    """非卡牌选项：查 data/zh_labels.json 的 option 对照；没有就不显示英文。"""
    from .data_loader import load_zh_labels

    table = load_zh_labels().get("option", {}) or {}
    hit = table.get(f"{okind}:{key_name}") or table.get(key_name)
    if hit:
        return str(hit)
    if key_name.isdigit():
        return f"选项{key_name}"
    return missing_zh_label(key_name)


def _unknown_item(category: str, key: str) -> str:
    from .options import load_options
    mapping = load_options().get("unknown_items") or {}
    fmt = mapping.get(category)
    return str(fmt).format(key=key) if fmt else missing_zh_label(key)


def kind_zh(frame: Any) -> str:
    if G is None or Kind is None:
        return "未知局面"
    try:
        k = int(frame.gvals[int(G.KIND)])
        name = Kind(k).name
        return kind_zh_name(name)
    except Exception:
        return "未知局面"


# 兼容旧导入名：对外仍可 from labels import ... 但映射来自 JSON
def KIND_ZH_get(name: str) -> str:
    return kind_zh_name(name)


def MAP_POINT_ZH_get(name: str) -> str:
    return map_point_zh(name)
