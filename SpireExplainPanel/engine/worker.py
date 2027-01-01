# -*- coding: utf-8 -*-
"""独立讲解进程：仅通过标准输入、输出与游戏内面板交换数据。"""
from __future__ import annotations

import base64
import json
import logging
import sys
import traceback
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# 只输出协议内容到 stdout；其他库的日志转到 stderr。
_protocol = sys.stdout
sys.stdout = sys.stderr


class Engine:
    def __init__(self, root: Path = HERE):
        from spire.vocab import Vocab
        from spire_explain.ingame import load_panel_config

        self.root = root
        cfg = load_panel_config().get("worker") or {}
        self.dirs = []
        for rel in cfg.get("vocab_dirs", ["vocab", "vocab/v01131"]):
            p = root / rel
            v = Vocab.load(p / "vocab.json")
            self.dirs.append((p, v))
        self.cache = {}
        self.fields = cfg.get("request_fields") or {
            "id": "id", "frame": "frame", "reply": "reply"
        }

    def resources(self, frame):
        from spire.vocab import Catalog
        from spire_explain.labels import LabelResources, load_localization, load_removal_ratings_map

        h = int(frame.vocab_hash) & 0xFFFFFFFF
        for p, v in self.dirs:
            if h == 0 or (int(v.hash) & 0xFFFFFFFF) == h:
                if p not in self.cache:
                    self.cache[p] = LabelResources(
                        vocab=v,
                        catalog=Catalog.load(p / "catalog.json", v),
                        localization=load_localization(p / "fair-localization-eng.json")
                        or load_localization(self.root / "vocab" / "fair-localization-eng.json"),
                        removal_ratings=load_removal_ratings_map(p / "removal-ratings.json"),
                    )
                return self.cache[p]
        raise ValueError(f"局面使用的卡牌编号表与讲解模组不一致（{h:08x}），请更新 SpireExplainPanel 的 vocab 数据。")

    def handle(self, req):
        from spire.proto import parse_frame
        from spire_explain.explain import build_explanation

        f = self.fields
        rid = req.get(f["id"])
        try:
            if req.get("run_list"):
                # v6.0.0：赛后复盘的对局列表（只读本地 history 目录）
                from spire_explain.run_review import list_runs
                rl = req.get("run_list") or {}
                return {"id": rid, "ok": True, "runs": list_runs(str(rl.get("dir") or ""), int(rl.get("limit") or 10), rl.get("result"), rl.get("mode"), rl.get("character"))}
            if req.get("run_review"):
                # v6.0.0：赛后复盘。默认只用本地预设；只有玩家点「让 API 分析」时才带 api=true。
                from spire_explain.run_review import review_file
                rv = req.get("run_review") or {}
                review = review_file(str(rv.get("path") or ""), rv.get("me"), rv.get("names") or {})
                if rv.get("api"):
                    from spire_explain.ai_api import analyze_review
                    review.update(analyze_review(review))
                return {"id": rid, "ok": True, "review": review}
            if req.get("coop_api_once"):
                from spire_explain.ai_api import analyze_coop
                snap = req.get("coop_snapshot") or {}
                panel = analyze_coop(snap if isinstance(snap, dict) else {})
                return {"id": rid, "ok": True, "panel": panel, "coop_api_lines": panel.get("coop_api_lines") or []}
            reply = req[f["reply"]]
            if not isinstance(reply, dict) or not reply.get("ok"):
                raise ValueError("没有收到有效的官方推荐。")
            frame = parse_frame(base64.b64decode(req[f["frame"]], validate=True))
            exp = build_explanation(frame, reply, self.resources(frame))
            panel = exp.panel()
            if not panel:
                raise ValueError("讲解面板内容生成失败。")
            if req.get("coop_local"):
                # v5.9.6：联机思路讲解固定只用本地预设，不调用 API；只有联机「让 API 分析」按钮会走 coop_api_once。
                panel["coop_local"] = True
                # 联机思路讲解不调用 API，但也要像单人一样补上黄条里的位置（地图从左往右第几个）。
                # 只补文字位置，不改推荐的是哪一项。
                try:
                    from spire_explain.ai_api import attach_meta
                    keep_row = panel.get("recommended_row")
                    meta_panel = attach_meta(panel, exp, frame)
                    if meta_panel.get("recommended_row", keep_row) == keep_row:
                        panel = meta_panel
                        panel["coop_local"] = True
                except Exception:
                    pass
            else:
              try:
                  from spire_explain.ai_api import enhance_panel
                  combat_once = bool(req.get("combat_api_once"))
                  chat_msg = req.get("chat_message")
                  if chat_msg is not None:
                      chat_msg = str(chat_msg)
                  panel = enhance_panel(
                      panel, exp, frame,
                      combat_api_once=combat_once,
                      chat_message=chat_msg,
                      skip_api=bool(req.get("deck_api_once")),
                  )
                  if req.get("deck_api_once"):
                      from spire_explain.ai_api import analyze_deck
                      panel = analyze_deck(panel, exp, frame)
              except Exception:
                  pass  # 可选的 AI 接口讲解出错时，继续使用本地讲解。
            actions = reply.get("actions") or []
            if actions and panel.get("recommended_row") != int(actions[0].get("row", -1)):
                raise ValueError("讲解与官方推荐不一致，已停止显示。")
            return {"id": rid, "ok": True, "panel": panel}
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            return {"id": rid, "ok": False, "error": f"{type(e).__name__}: {e}"}


def main():
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    engine = Engine()
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        req = {}
        try:
            req = json.loads(line.decode("utf-8-sig"))
            out = engine.handle(req)
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            out = {"id": req.get("id") if isinstance(req, dict) else None,
                   "ok": False, "error": f"{type(e).__name__}: {e}"}
        _protocol.write(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n")
        _protocol.flush()


if __name__ == "__main__":
    main()
