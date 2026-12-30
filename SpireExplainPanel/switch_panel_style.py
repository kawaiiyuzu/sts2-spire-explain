# -*- coding: utf-8 -*-
"""游戏外选择讲解面板的字体和黄框颜色。

写入 mods/SpireExplainPanel/ingame_panel.json 的 ui.font_choice 和 ui.yellow_color。
默认 default：保持现在的字体（游戏自带思源宋体）和黄色。改完重启游戏生效。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def locate() -> Path:
    for p in (HERE / "ingame_panel.json", HERE / "engine" / "spire_explain" / "data" / "ingame_panel.json"):
        if p.is_file():
            return p
    raise SystemExit("没有找到 ingame_panel.json。请先安装思路讲解模组。")


def show(ui: dict) -> None:
    fonts = ui.get("font_choices") or {}
    colors = ui.get("yellow_colors") or {}
    print("当前字体：" + str(ui.get("font_choice") or "default"))
    print("当前黄框颜色：" + str(ui.get("yellow_color") or "default"))
    print()
    print("可选字体：")
    for i, (k, v) in enumerate(fonts.items(), 1):
        print(f"  {i}. {k}  {v.get('name', '')}")
    print("  也可以直接写系统里已安装的字体名。")
    print()
    print("可选黄框颜色：")
    for i, (k, v) in enumerate(colors.items(), 1):
        print(f"  {i}. {k}  {v.get('name', '')}")
    print("  也可以直接写颜色代码，例如 #7ec8ff。")


def pick(table: dict, raw: str) -> str:
    raw = raw.strip()
    keys = list(table)
    if raw.isdigit() and 1 <= int(raw) <= len(keys):
        return keys[int(raw) - 1]
    for k, v in table.items():
        if raw.lower() == k.lower() or raw == str(v.get("name", "")):
            return k
    return raw


def valid_color(table: dict, value: str) -> bool:
    if value in table:
        return True
    return bool(re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", value))


def main() -> int:
    path = locate()
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    ui = cfg.setdefault("ui", {})
    fonts = ui.get("font_choices") or {}
    colors = ui.get("yellow_colors") or {}
    args = sys.argv[1:]
    if args and args[0] in ("--show", "-l"):
        show(ui)
        return 0
    if len(args) >= 2:
        font, color = args[0], args[1]
    else:
        show(ui)
        print()
        font = input("字体（序号、代号或字体名，直接回车不改）：").strip()
        color = input("黄框颜色（序号、代号或颜色代码，直接回车不改）：").strip()
    changed = []
    if font:
        ui["font_choice"] = pick(fonts, font)
        changed.append("字体：" + ui["font_choice"])
    if color:
        c = pick(colors, color)
        if not valid_color(colors, c):
            print("颜色没有认出来，黄框颜色没有改。请填序号、代号或 #RRGGBB。")
        else:
            ui["yellow_color"] = c
            changed.append("黄框颜色：" + c)
    if changed:
        path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("已保存。" + "；".join(changed) + "。重启游戏后生效。")
    else:
        print("没有修改。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
