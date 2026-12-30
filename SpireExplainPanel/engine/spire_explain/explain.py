# -*- coding: utf-8 -*-
"""把推理响应 + 局面整理成中文讲解。阈值与免责声明来自 data/explain_rules.json。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .data_loader import card_type_zh, kind_zh_name, load_explain_rules, map_point_zh
from .deck_assess import DeckAssessment, assess_deck
from .labels import ActionLabel, LabelResources, kind_zh, label_actions
from . import reasons


@dataclass
class RankedAction:
    row: int
    label: ActionLabel | None
    prob: float
    logit: float
    delta_logit: float
    banned: bool

    @property
    def short(self) -> str:
        if self.label is not None:
            return self.label.short
        return f"动作#{self.row}"


@dataclass
class Explanation:
    kind: str
    kind_zh: str
    pwin: float | None
    value: float | None
    floors_pred: float | None
    hp_pred: float | None
    entropy_norm: float | None
    recommended: RankedAction | None
    ranked: list[RankedAction] = field(default_factory=list)
    why_lines: list[str] = field(default_factory=list)
    compare_lines: list[str] = field(default_factory=list)
    deck: DeckAssessment | None = None
    ux_guard_note: str | None = None
    model_name: str | None = None
    disclaimer: str = ""
    kind_sub: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "kind_zh": self.kind_zh,
            "pwin": self.pwin,
            "value": self.value,
            "floors_pred": self.floors_pred,
            "hp_pred": self.hp_pred,
            "entropy_norm": self.entropy_norm,
            "recommended": None
            if self.recommended is None
            else {
                "row": self.recommended.row,
                "short": self.recommended.short,
                "prob": self.recommended.prob,
                "delta_logit": self.recommended.delta_logit,
                "banned": self.recommended.banned,
            },
            "ranked": [
                {
                    "row": a.row,
                    "short": a.short,
                    "prob": a.prob,
                    "logit": a.logit,
                    "delta_logit": a.delta_logit,
                    "banned": a.banned,
                }
                for a in self.ranked
            ],
            "why_lines": list(self.why_lines),
            "compare_lines": list(self.compare_lines),
            "deck": None if self.deck is None else self.deck.as_dict(),
            "ux_guard_note": self.ux_guard_note,
            "model_name": self.model_name,
            "disclaimer": self.disclaimer,
            "markdown": self.to_markdown(),
            "panel": self.panel(),
        }

    def panel(self) -> dict[str, Any]:
        try:
            from .ingame import build_panel
            return build_panel(self)
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning("spire_explain panel failed (%s: %s)", type(e).__name__, e)
            return {}

    def to_markdown(self) -> str:
        lines: list[str] = []
        lines.append("## 思路讲解（SpireExplain）")
        lines.append("")
        lines.append(self.disclaimer)
        lines.append("")
        head = f"**局面**：{self.kind_zh}"
        if self.pwin is not None:
            head += f" · 估计通关率 **{self.pwin * 100:.1f}%**"
        if self.value is not None:
            pass
        if self.floors_pred is not None:
            head += f" · 预计还能走约 {self.floors_pred:.1f} 层"
        if self.hp_pred is not None:
            head += f" · 战斗内预计血量 {self.hp_pred:.1f}"
        lines.append(head)
        if self.model_name:
            lines.append(f"**模型**：{self.model_name}")
        lines.append("")
        if self.recommended is not None:
            lines.append(
                f"### 推荐：{self.recommended.short}（概率 {self.recommended.prob * 100:.1f}%）"
            )
        else:
            lines.append("### 推荐：暂无")
        lines.append("")
        if self.why_lines:
            lines.append("### 为什么选这个")
            for x in self.why_lines:
                lines.append(f"- {x}")
            lines.append("")
        if self.compare_lines:
            lines.append("### 和其他选项比")
            for x in self.compare_lines:
                lines.append(f"- {x}")
            lines.append("")
        if self.ux_guard_note:
            lines.append(f"**官方规则**：{self.ux_guard_note}")
            lines.append("")
        if self.deck is not None:
            lines.append("### 实时卡组评估")
            d = self.deck
            type_s = "，".join(f"{k}{v}" for k, v in d.by_type.items()) or "无"
            lines.append(f"- 规模：约 **{d.total}** 张；类型分布：{type_s}")
            if d.hp is not None and d.max_hp is not None:
                status = f"- 状态：血量 {d.hp}/{d.max_hp}"
                if d.gold is not None:
                    status += f"，金币 {d.gold}"
                if d.floor is not None:
                    status += f"，楼层 {d.floor}"
                lines.append(status)
            for n in d.notes:
                lines.append(f"- {n}")
            if d.weak_cards:
                lines.append("- 评分偏低（更常被优先删除）：" + "；".join(d.weak_cards))
            lines.append("")
        if self.ranked:
            lines.append("### 候选概率（模型输出）")
            for a in self.ranked[:8]:
                mark = " ← 推荐" if self.recommended and a.row == self.recommended.row else ""
                ban = " [已屏蔽]" if a.banned else ""
                lines.append(
                    f"- {a.short}: {a.prob * 100:.1f}%{ban}{mark}".rstrip()
                )
            lines.append("")
        return "\n".join(lines)




def _f(x: Any, default: float | None = None) -> float | None:
    try:
        v = float(x)
        if v != v:
            return default
        return v
    except Exception:
        return default


def build_explanation(
    frame: Any,
    resp: Mapping[str, Any],
    resources: LabelResources,
    *,
    top_k: int | None = None,
) -> Explanation:
    rules = load_explain_rules()
    prob_rules = rules.get("probability") or {}
    if top_k is None:
        top_k = int(prob_rules.get("top_k", 5))
    disclaimer = str(rules.get("disclaimer") or "")

    labels = label_actions(frame, resources)
    by_row = {a.row: a for a in labels}

    kind_name = "UNKNOWN"
    kind_sub = 0
    try:
        from spire.schema import G, Kind  # type: ignore

        kind_name = Kind(int(frame.gvals[int(G.KIND)])).name
        kind_sub = int(frame.gvals[int(G.KIND_SUB)])
    except Exception:
        pass

    ranked: list[RankedAction] = []
    for item in list(resp.get("actions") or []):
        row = int(item.get("row", -1))
        ranked.append(
            RankedAction(
                row=row,
                label=by_row.get(row),
                prob=float(item.get("prob") or 0.0),
                logit=float(item.get("logit") or 0.0),
                delta_logit=float(item.get("delta_logit") or 0.0),
                banned=bool(item.get("banned")),
            )
        )
    # 官方服务把最终选中的动作放在第一条。讲解始终沿用这一条，不另行挑选。
    recommended = ranked[0] if ranked else None
    ranked.sort(key=lambda a: (a is not recommended, a.banned, -a.prob, -a.logit, a.row))

    deck = assess_deck(frame, resources)
    pwin = _f(resp.get("pwin"))
    floors_pred = _f(resp.get("floors_pred"))
    hp_pred = _f(resp.get("hp_pred"))

    why: list[str] = []
    compare: list[str] = []
    legal = [a for a in ranked if not a.banned or a is recommended]

    if recommended is not None:
        why.extend(reasons.build_reasons(frame, kind_name, recommended, legal, deck, resources))
        others = [a for a in legal if a.row != recommended.row]
        if others:
            second = others[0]
            line = (
                f"模型数据更看好它，大概有 {recommended.prob * 100:.1f}% 的把握；"
                f"旁边还有{reasons.name(second)}（大约 {second.prob * 100:.1f}%）"
            )
        else:
            line = f"模型数据基本就定在这一步了（大约 {recommended.prob * 100:.1f}%）"
        if pwin is not None:
            line += f"；模型估计这局的通关率大约是 {pwin * 100:.1f}%"
        why.append(line + "。")
        why.append(str(rules.get("situation_note") or ""))

        for a in others[: max(1, top_k - 1)]:
            compare.append(f"{reasons.describe(a, frame)}（概率 {a.prob * 100:.1f}%）")

    ux_note = None
    status = resp.get("status") if isinstance(resp.get("status"), dict) else {}
    ev = resp.get("ux_guard_event") or status.get("ux_guard_event")
    reason = resp.get("ux_guard_reason") or status.get("ux_guard_reason")
    if ev:
        ux_note = "模型数据的附加规则调整过这次的最终推荐，这里解释的是模型数据最终给出的结果。"
        if reason:
            ux_note += f"（{reason}）"

    model = None
    mc = resp.get("model_character")
    if mc:
        from .data_loader import load_zh_labels

        model = (load_zh_labels().get("characters") or {}).get(str(mc))

    return Explanation(
        kind=kind_name,
        kind_zh=kind_zh_name(kind_name) if kind_name != "UNKNOWN" else kind_zh(frame),
        pwin=pwin,
        value=_f(resp.get("value")),
        floors_pred=floors_pred,
        hp_pred=hp_pred,
        entropy_norm=_f(resp.get("entropy_norm")),
        recommended=recommended,
        ranked=ranked,
        why_lines=why,
        compare_lines=compare,
        deck=deck,
        ux_guard_note=ux_note,
        model_name=model,
        disclaimer=disclaimer,
        kind_sub=kind_sub,
    )
