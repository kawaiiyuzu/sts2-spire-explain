#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装独立讲解模组到 mods/SpireExplainPanel。不会修改 SpireAdvisor 文件夹。"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
from pathlib import Path

DEFAULT_DIR = Path(r"D:\Steam\steamapps\common\Slay the Spire 2\mods\SpireAdvisor")
DEFAULT_CANDIDATES = [
    DEFAULT_DIR,
    Path(r"C:\Program Files (x86)\Steam\steamapps\common\Slay the Spire 2\mods\SpireAdvisor"),
    Path(r"C:\Program Files\Steam\steamapps\common\Slay the Spire 2\mods\SpireAdvisor"),
    Path(r"E:\Steam\steamapps\common\Slay the Spire 2\mods\SpireAdvisor"),
    Path(r"E:\SteamLibrary\steamapps\common\Slay the Spire 2\mods\SpireAdvisor"),
    Path(r"D:\SteamLibrary\steamapps\common\Slay the Spire 2\mods\SpireAdvisor"),
]
ROOT = Path(__file__).resolve().parent
MOD = "SpireExplainPanel"


class InstallError(Exception):
    pass


def find_mods(given: Path | None) -> Path:
    if given is not None:
        p = given
        if p.name == "mods" and p.is_dir():
            return p
        if p.name in ("SpireAdvisor", MOD) and p.is_dir():
            return p.parent
        if p.name == "server" and p.parent.name == "SpireAdvisor" and p.is_dir():
            return p.parent.parent
        if (p / "mods").is_dir():
            return p / "mods"
        if (p / "SpireAdvisor").is_dir():
            return p
        raise InstallError(f"没有找到游戏的 mods 文件夹：{p}")
    for c in DEFAULT_CANDIDATES:
        if c.is_dir():
            return c.parent
    raise InstallError(
        "没有找到已安装的 SpireAdvisor。已经找过这些位置：\n  "
        + "\n  ".join(map(str, DEFAULT_CANDIDATES))
        + "\n可以把游戏的 mods 文件夹拖到「安装思路讲解.bat」上再松开。"
    )


def inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _keep_panel_style(target: Path, new: Path) -> None:
    """升级时保留用户在游戏外选过的面板字体和黄框颜色。"""
    old_path = target / "ingame_panel.json"
    if not old_path.is_file():
        return
    try:
        old_ui = json.loads(old_path.read_text(encoding="utf-8-sig")).get("ui") or {}
    except Exception:
        return
    for name in ("ingame_panel.json", "engine/spire_explain/data/ingame_panel.json"):
        path = new / name
        if not path.is_file():
            continue
        try:
            cfg = json.loads(path.read_text(encoding="utf-8-sig"))
            ui = cfg.setdefault("ui", {})
            changed = False
            for key in ("font_choice", "yellow_color"):
                value = old_ui.get(key)
                if isinstance(value, str) and value.strip() and value.strip() != "default":
                    ui[key] = value
                    changed = True
            if changed:
                path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except Exception:
            continue


def install(mods: Path, addon: Path, root: Path = ROOT) -> Path:
    mods = mods.resolve()
    target = mods / MOD
    official = mods / "SpireAdvisor"
    if target.is_symlink() or inside(target, official) or inside(official, target):
        raise InstallError("讲解模组的安装位置不安全，已停止安装。")
    # 源码目录是 companion/SpireExplainPanel 和 server_addon；分享包是 SpireExplainPanel，讲解程序在它的 engine 里。
    companion = root / "companion" / MOD
    if not (companion / f"{MOD}.dll").is_file() and (root / MOD / f"{MOD}.dll").is_file():
        companion = root / MOD
        addon = companion / "engine" / "spire_explain"
    required = [
        companion / f"{MOD}.dll",
        companion / f"{MOD}.json",
        addon / "data" / "ingame_panel.json",
        addon.parent / "worker.py",
        addon.parent / "spire" / "proto.py",
        addon.parent / "vocab" / "vocab.json",
    ]
    for p in required:
        if not p.is_file():
            raise InstallError(f"安装包不完整，缺少 {p.name}。请把压缩包完整解压后再试。")
    if target.exists():
        if not target.is_dir():
            raise InstallError(f"安装位置不是文件夹：{target}")
        manifest = target / f"{MOD}.json"
        try:
            own = json.loads(manifest.read_text(encoding="utf-8-sig")).get("id") == MOD
        except Exception:
            own = False
        if not own:
            raise InstallError(f"{target} 已存在，但无法确认它是思路讲解模组。没有改动它。")

    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    # 临时目录放在 mods 同级，避免游戏把临时目录识别成另一个模组。
    staging = Path(tempfile.mkdtemp(prefix=".spireexplain-", dir=str(mods.parent)))
    backup = staging / "previous"
    moved_old = False
    try:
        new = staging / "new"
        new.mkdir()
        for name in (f"{MOD}.dll", f"{MOD}.json"):
            shutil.copy2(companion / name, new / name)
        coop_src = companion / "coop_data"
        if coop_src.is_dir():
            shutil.copytree(coop_src, new / "coop_data", ignore=ignore)
        engine = new / "engine"
        engine.mkdir()
        for name in ("spire_explain", "spire", "vocab"):
            src = addon if name == "spire_explain" else addon.parent / name
            shutil.copytree(src, engine / name, ignore=ignore)
        for name in ("worker.py", "LICENSE-SpireAdvisor.txt"):
            shutil.copy2(addon.parent / name, engine / name)

        config = json.loads((addon / "data" / "ingame_panel.json").read_text(encoding="utf-8-sig"))
        location_file = engine / "spire_explain" / "data" / "ingame_panel.json"
        content = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
        location_file.write_text(content, encoding="utf-8")
        (new / "ingame_panel.json").write_text(content, encoding="utf-8")

        # 可选 AI 接口讲解：安装模式设置、厂商列表和空的密钥示例；重装时保留用户已填的密钥和改过的设置。
        for name in ("ai_explain.json", "ai_providers.json", "persona.json", "community_slang.json"):
            src = addon / "data" / name
            if src.is_file():
                shutil.copy2(src, new / name)
        # 分享包把设置工具和提示词示例放在 SpireExplainPanel 里，源码目录则放在根目录。
        shared_layout = companion == root / MOD

        def helper(name: str) -> Path:
            candidate = companion / name if shared_layout else root / name
            if not candidate.is_file():
                candidate = root / name
            return candidate

        example = helper("api_key.example.txt")
        if example.is_file():
            shutil.copy2(example, new / "api_key.example.txt")
            shutil.copy2(example, new / "api_key.txt")
        for name in ("切换讲解模式.bat", "switch_mode.py", "切换讲解性格.bat", "switch_persona.py", "切换面板字体和颜色.bat", "switch_panel_style.py", "custom_persona.example.txt", "custom_persona_deepseek.txt"):
            source = helper(name)
            if source.is_file():
                shutil.copy2(source, new / name)
        if target.is_dir():
            _keep_panel_style(target, new)
            for name in ("api_key.txt", "api_key_xai.txt", "api_key_deepseek.txt", "ai_explain.json", "persona.json", "panel_layout.json", "run_tokens.json", "explain_cache.json", "custom_persona_deepseek.txt"):
                old_file = target / name
                if old_file.is_file():
                    shutil.copy2(old_file, new / name)
            # 旧版随包的大肥鱼提示词会反复写「尾巴一摆」。升级时换成新提示词；用户自己改过、且不含这句的文件仍保留。
            old_fish = new / "custom_persona_deepseek.txt"
            shipped_fish = helper("custom_persona_deepseek.txt")
            if old_fish.is_file() and shipped_fish.is_file():
                try:
                    if "尾巴一摆" in old_fish.read_text(encoding="utf-8-sig"):
                        shutil.copy2(shipped_fish, old_fish)
                except Exception:
                    pass
            _merge_persona(target, new, addon)

        if target.exists():
            os.replace(target, backup)
            moved_old = True
        try:
            os.replace(new, target)
        except Exception:
            if moved_old:
                os.replace(backup, target)
                moved_old = False
            raise
    finally:
        # 若恢复失败，保留旧版备份，避免丢失用户文件。
        if not (backup.exists() and not target.exists()):
            shutil.rmtree(staging, ignore_errors=True)
    return target



def _merge_persona(target: Path, new: Path, addon: Path) -> None:
    """升级时沿用新版的语气文本，保留用户选的性格和自定义人格提示词。

    旧版默认是「可爱」，无法区分是默认还是用户自己选的；旧默认一律换成新的「默认」。
    v5.4 起不再让 panel_layout.json 的 persona 盖过 persona.json；升级时清掉旧字段。
    """
    try:
        fresh = json.loads((addon / "data" / "persona.json").read_text(encoding="utf-8-sig"))
        old_path = target / "persona.json"
        if not old_path.is_file():
            return
        old = json.loads(old_path.read_text(encoding="utf-8-sig"))
        active = str(old.get("active") or "").strip()
        if active in ("", "cute") or active not in (fresh.get("personas") or {}):
            active = "default"
        fresh["active"] = active
        fresh["custom_api_style"] = str(old.get("custom_api_style") or "")
        (new / "persona.json").write_text(json.dumps(fresh, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        # 保留用户手写的自定义提示词文件
        custom = target / "custom_persona.txt"
        if custom.is_file():
            shutil.copy2(custom, new / "custom_persona.txt")
        # 清掉旧版游戏内语气覆盖，避免盖过游戏外 / 设置里的选择
        for base in (new,):
            lay = base / "panel_layout.json"
            if not lay.is_file():
                # 可能从旧目录复制过来
                pass
        old_lay = target / "panel_layout.json"
        if old_lay.is_file():
            try:
                lay = json.loads(old_lay.read_text(encoding="utf-8-sig"))
                if isinstance(lay, dict):
                    lay.pop("persona", None)
                    (new / "panel_layout.json").write_text(
                        json.dumps(lay, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                    )
            except Exception:
                pass
    except Exception as e:
        print("语气配置合并失败，沿用旧的 persona.json：", e)

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spire-advisor-dir", "--mods-dir", dest="spire_advisor_dir", type=Path, default=None,
                    help="游戏的 mods 文件夹；也可传入用于定位的 SpireAdvisor 文件夹")
    ap.add_argument("--addon-dir", type=Path, default=ROOT / "server_addon" / "spire_explain")
    args = ap.parse_args(argv)
    try:
        mods = find_mods(args.spire_advisor_dir)
        target = install(mods, args.addon_dir.resolve())
    except InstallError as e:
        print(f"[安装失败] {e}")
        return 1
    except PermissionError:
        print("[安装失败] 没有写入权限，或者文件正被占用。请先完全退出杀戮尖塔2，再双击一次安装。")
        return 1
    except Exception as e:
        print(f"[安装失败] {type(e).__name__}: {e}")
        return 1

    print(f"安装完成：{target}")
    print("官方 SpireAdvisor 文件夹没有做任何改动。")
    server = mods / "SpireAdvisor" / "server"
    try:
        advisor = server / "advisor_server.py"
        legacy = (server / "spire_explain").exists() or (
            advisor.is_file() and "# --- SpireExplain hook begin ---" in advisor.read_text(encoding="utf-8-sig")
        )
    except OSError:
        legacy = False
    if legacy:
        print("[提示] SpireAdvisor 里还留有旧版讲解。本安装程序没有改动它；建议恢复官方 SpireAdvisor 文件后再使用。")
    print("请从 Steam 启动游戏，在游戏的模组设置里启用 SpireExplain（游戏内思路讲解）。如提示重启，再重启一次。")
    print("进入对局并出现 AI 建议后，屏幕左上方会显示中文讲解面板。")
    print(r"卸载：退出游戏，删除 mods\SpireExplainPanel 文件夹。")
    print("默认使用本地内置讲解，不需要联网。")
    print("可选：想用自己的 AI 接口写讲解时，双击 mods\SpireExplainPanel\切换讲解模式.bat，")
    print("按提示选择厂商并填入自己的 API 密钥，然后重启游戏。")
    return 0


if __name__ == "__main__":
    import sys
    if os.name == "nt":
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
