#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""切换讲解语气，并可选填写自定义人格提示词。

语气在游戏外修改。面板上不再提供设置按钮。
选择会写入 persona.json 的 active；自定义提示词写入 custom_api_style，
也可直接编辑同目录的 custom_persona.txt（优先）。
不再用 panel_layout.json 的 persona 盖过这里的选择。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read_json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8-sig"))


def write_json(p: Path, data: dict) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2) + chr(10)
    p.write_text(text, encoding="utf-8")


def locate_persona() -> Path:
    for p in (HERE / "persona.json", HERE / "engine" / "spire_explain" / "data" / "persona.json"):
        if p.is_file():
            return p
    raise SystemExit("没有找到 persona.json。请先安装思路讲解模组。")


def clear_layout_persona() -> None:
    layout = HERE / "panel_layout.json"
    if not layout.is_file():
        return
    try:
        lay = read_json(layout)
        if isinstance(lay, dict) and "persona" in lay:
            lay.pop("persona", None)
            write_json(layout, lay)
    except Exception:
        pass


def main() -> int:
    path = locate_persona()
    data = read_json(path)
    personas = data.get("personas") or {}
    if not isinstance(personas, dict) or not personas:
        raise SystemExit("persona.json 里没有可用语气。")
    items = []
    for pid, p in personas.items():
        if isinstance(p, dict):
            items.append((str(p.get("id") or pid), str(p.get("name") or pid), str(p.get("short") or "")))
    active = str(data.get("active") or "")
    cur = next((f"{n}（{i}）" for i, n, _ in items if i == active), active or "未设置")
    custom = str(data.get("custom_api_style") or "").strip()
    custom_file = HERE / "custom_persona.txt"
    if custom_file.is_file() and custom_file.read_text(encoding="utf-8-sig").strip():
        n = len(custom_file.read_text(encoding="utf-8-sig").strip())
        custom_note = f"已启用 custom_persona.txt（{n} 字）"
    elif custom:
        custom_note = f"已填写 custom_api_style（{len(custom)} 字）"
    else:
        custom_note = "未填写（使用当前语气自带提示）"
    print("当前语气：", cur)
    print("自定义人格提示词：", custom_note)
    print("可选：")
    for idx, (i, n, s) in enumerate(items, 1):
        mark = " ← 当前" if i == active else ""
        extra = (" - " + s) if s else ""
        print(f"  {idx}. {n}（{i}）{extra}{mark}")
    print("  c. 编辑自定义人格提示词（写入 persona.json 的 custom_api_style）")
    print("  0. 取消")
    raw = input("请输入编号（或性格 id/中文名 / c）：").strip()
    if raw in ("", "0"):
        print("已取消。")
        return 0
    if raw.lower() == "c":
        print("请输入自定义人格提示词（直接回车清空；多行请改 custom_persona.txt）：")
        line = input("> ")
        data["custom_api_style"] = line.strip()
        write_json(path, data)
        clear_layout_persona()
        print("已保存自定义人格提示词。" if line.strip() else "已清空自定义人格提示词。")
        print("下一次新的讲解会用新提示；修改语气不会立刻重新调用 API。")
        return 0
    chosen = None
    if raw.isdigit():
        choice = int(raw)
        if 1 <= choice <= len(items):
            chosen = items[choice - 1]
    if chosen is None:
        for i, n, s in items:
            if raw == i or raw == n:
                chosen = (i, n, s)
                break
    if chosen is None:
        raise SystemExit("输入无效。")
    i, n, _ = chosen
    data["active"] = i
    write_json(path, data)
    clear_layout_persona()
    ai = HERE / "ai_explain.json"
    if ai.is_file():
        try:
            cfg = read_json(ai)
            if "persona" in cfg:
                cfg["persona"] = ""
                write_json(ai, cfg)
        except Exception:
            pass
    print(f"已切换为：{n}（{i}）。下一次新的讲解会用新语气；没生效时重启游戏。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
