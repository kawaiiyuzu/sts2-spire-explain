#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""切换讲解模式：本地内置讲解 / 自己的 AI 接口。只修改本文件夹里的 ai_explain.json 和 api_key.txt。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CFG = HERE / "ai_explain.json"
PROVIDERS = HERE / "ai_providers.json"
KEY = HERE / "api_key.txt"


def read_json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8-sig"))


def write_json(p: Path, data: dict) -> None:
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def has_key() -> bool:
    if not KEY.is_file():
        return False
    for line in KEY.read_text(encoding="utf-8-sig").splitlines():
        if line.strip() and not line.strip().startswith("#"):
            return True
    return bool((os.environ.get("SPIRE_EXPLAIN_API_KEY") or "").strip())


def save_key(value: str) -> None:
    KEY.write_text(
        "# 你自己的 AI 接口密钥。分享模组给朋友前请删掉这一行下面的密钥。\n" + value.strip() + "\n",
        encoding="utf-8",
    )


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def show(cfg: dict, providers: dict) -> None:
    mode = str(cfg.get("mode") or "local")
    pid = str(cfg.get("provider") or "")
    p = providers.get(pid) or {}
    print("当前模式：" + ("自己的 AI 接口" if mode == "api" else "本地内置讲解"))
    if mode == "api":
        print(f"  厂商：{p.get('name', pid)}（{pid}）")
        print(f"  模型：{cfg.get('model') or p.get('model') or '（未设置）'}")
        print(f"  接口地址：{cfg.get('base_url') or p.get('base_url') or '（未设置）'}")
        print("  密钥：" + ("已填写" if has_key() else "还没填写"))


def choose_api(cfg: dict, providers: dict) -> None:
    ids = list(providers)
    print("\n可选厂商：")
    for i, pid in enumerate(ids, 1):
        p = providers[pid]
        print(f"  {i}. {p.get('name', pid)}  [{pid}]  默认模型：{p.get('model') or '需自己填写'}")
    cur = str(cfg.get("provider") or "")
    raw = ask(f"输入编号或厂商代号（直接回车保持 {cur or ids[0]}）：")
    if raw:
        if raw.isdigit() and 1 <= int(raw) <= len(ids):
            pid = ids[int(raw) - 1]
        elif raw.lower() in providers:
            pid = raw.lower()
        else:
            print("没有这个厂商，未做修改。")
            return
    else:
        pid = cur if cur in providers else ids[0]
    p = providers[pid]
    changed_provider = pid != cur
    cfg["provider"] = pid
    default_model = p.get("model") or ""
    cur_model = "" if changed_provider else str(cfg.get("model") or "")
    m = ask(f"模型名（直接回车使用 {cur_model or default_model or '空'}）：")
    if m:
        cfg["model"] = "" if m == default_model else m
    elif changed_provider:
        cfg["model"] = ""
    if pid == "custom" or not p.get("base_url"):
        b = ask(f"接口地址 base_url（例如 https://example.com/v1，直接回车保持 {cfg.get('base_url') or '空'}）：")
        if b:
            cfg["base_url"] = b
    elif changed_provider:
        cfg["base_url"] = ""
    if not p.get("key_optional") or pid == "custom":
        k = ask("粘贴你自己的 API 密钥（直接回车保持不变）：")
        if k:
            save_key(k)
    cfg["mode"] = "api"
    write_json(CFG, cfg)
    print("\n已切换为：自己的 AI 接口。")
    if not has_key() and not p.get("key_optional"):
        print("注意：还没有填写密钥，游戏里会自动使用本地讲解。")


def main(argv: list[str]) -> int:
    if not CFG.is_file() or not PROVIDERS.is_file():
        print("找不到 ai_explain.json 或 ai_providers.json。请在 mods\\SpireExplainPanel 文件夹里运行。")
        return 1
    try:
        cfg = read_json(CFG)
        providers = read_json(PROVIDERS).get("providers") or {}
    except Exception as e:
        print(f"配置文件无法读取：{e}")
        return 1
    print("==== 杀戮尖塔2 思路讲解：切换讲解模式 ====")
    show(cfg, providers)
    # 命令行用法：switch_mode.py local | api [厂商] [模型]
    if argv:
        cmd = argv[0].lower()
        if cmd == "local":
            cfg["mode"] = "local"
        elif cmd == "api":
            cfg["mode"] = "api"
            if len(argv) > 1:
                if argv[1].lower() not in providers:
                    print("没有这个厂商：" + argv[1])
                    return 1
                if argv[1].lower() != cfg.get("provider"):
                    cfg["model"] = ""
                    cfg["base_url"] = ""
                cfg["provider"] = argv[1].lower()
            if len(argv) > 2:
                cfg["model"] = argv[2]
        else:
            print("用法：switch_mode.py local 或 switch_mode.py api [厂商] [模型]")
            return 1
        write_json(CFG, cfg)
        print()
        show(cfg, providers)
        print("重启游戏后生效。")
        return 0
    print("\n  1. 本地内置讲解（默认，不需要联网）")
    print("  2. 自己的 AI 接口（需要自己的 API 密钥）")
    print("  3. 不修改，退出")
    choice = ask("请输入 1、2 或 3：")
    if choice == "1":
        cfg["mode"] = "local"
        write_json(CFG, cfg)
        print("\n已切换为：本地内置讲解。")
    elif choice == "2":
        choose_api(cfg, providers)
    else:
        print("没有修改。")
        return 0
    print("请重启游戏，新的模式才会生效。")
    return 0


if __name__ == "__main__":
    if os.name == "nt":
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main(sys.argv[1:]))
