"""按人工分组 pages.json 从 timeline.json 解析时间并抽帧（主图 / 阶段图 / 其他画面参考），写出 pages_resolved.json。

用法：
  python scripts/apply_pages.py <timeline.json> <pages.json> --out <输出目录> [--roi 0,0,1280,625]

pages.json 格式（由模型看过总览图后编写）：
  {"pages": [
     {"id": "P01", "title": "...", "segments": [1, 2]},        # segments: events 输出的段号；最后一段的末帧 = 主图
     {"id": "P03", "title": "...", "segments": [5, 6], "first": true, "stages": [5]},
                                                                     # first: 额外抽第一段首帧；stages: 指定哪些段作阶段图
     {"id": "X01", "title": "推广：xxx", "segments": [7], "kind": "promo"}   # promo → 其他画面参考/
  ]}
阶段图默认 = 组内前面各段的末帧；命名 S<页号两位>-<序号>。pages_resolved.json 记录每页 start_t/end_t/final_t，供字幕归属与文档使用。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))


def run_tool(args):
    """video_tools.py 需要 cv2：有 uv 就用 uv run，否则用当前解释器。"""
    tool = os.path.join(HERE, "video_tools.py")
    uv = shutil.which("uv")
    cmd = [uv, "run", tool] + args if uv else [sys.executable, tool] + args
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = "\n".join(ln for ln in (r.stdout + r.stderr).splitlines()
                    if not ln.startswith(("Installed", "Downloading", " Downloaded", "Resolved", "Prepared", "Audited")))
    if r.returncode != 0:
        raise SystemExit(f"video_tools.py 失败:\n{out[-2000:]}")
    return out


def safe_name(s):
    """只保留字母 / 数字 / 下划线 / 中日韩文字，其余（标点、符号、空格）折叠为单个下划线。"""
    s = re.sub(r"^\s*推广[：:]\s*", "", s)
    return re.sub(r"_+", "_", re.sub(r"[^\w]+", "_", s, flags=re.UNICODE)).strip("_")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("timeline")
    ap.add_argument("pages")
    ap.add_argument("--out", required=True)
    ap.add_argument("--roi", help="裁剪区域，与 events 一致（如 0,0,960,620）")
    ap.add_argument("--no-pick", action="store_true", help="只解析时间、写 pages_resolved.json，不抽帧")
    a = ap.parse_args()
    tl = json.load(open(a.timeline, encoding="utf-8"))
    segs = tl["pages"]
    groups = json.load(open(a.pages, encoding="utf-8"))["pages"]
    video = tl["video"]

    resolved, mains, stages, promos = [], [], [], []
    for g in groups:
        idx = g["segments"]
        for i in idx:
            if i < 1 or i > len(segs):
                raise SystemExit(f"{g['id']}: 段号 {i} 超出范围（共 {len(segs)} 段）")
        first, last = segs[idx[0] - 1], segs[idx[-1] - 1]
        r = {"id": g["id"], "title": g["title"], "kind": g.get("kind", "page"),
             "segments": idx, "start_t": first["start_t"], "end_t": last["end_t"],
             "final_t": last["final_t"], "stages": []}
        if r["kind"] == "promo":
            r["main"] = f"其他画面参考/{g['id']}_{safe_name(g['title'])}.png"
            promos.append((last["final_t"], f"{g['id']}_{safe_name(g['title'])}"))
        else:
            r["main"] = f"slides/{g['id']}.png"
            mains.append((last["final_t"], g["id"]))
            st_ids = g.get("stages") or idx[:-1]
            k = 0
            if g.get("first"):
                k += 1
                stages.append((first["first_t"], f"S{g['id'][1:]}-{k}"))
                r["stages"].append({"file": f"slides/stages/S{g['id'][1:]}-{k}.png", "t": first["first_t"], "what": "首帧"})
            for si in st_ids:
                k += 1
                s = segs[si - 1]
                stages.append((s["final_t"], f"S{g['id'][1:]}-{k}"))
                r["stages"].append({"file": f"slides/stages/S{g['id'][1:]}-{k}.png", "t": s["final_t"],
                                    "what": f"段 {si} 末帧"})
        resolved.append(r)

    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "_work", "pages_resolved.json"), "w", encoding="utf-8") as fp:
        json.dump(resolved, fp, ensure_ascii=False, indent=1)
    n_main = sum(1 for r in resolved if r["kind"] != "promo")
    print(f"{len(resolved)} 组：{n_main} 页主图，{len(stages)} 张阶段图，{len(promos)} 张其他画面参考")

    if not a.no_pick:
        roi = ["--roi", a.roi] if a.roi else []
        if mains:
            print(run_tool(["pick", video, a.out, "--times", ",".join(f"{t:.3f}" for t, _ in mains),
                            "--names", ",".join(n for _, n in mains)] + roi)[-400:])
        if stages:
            print(run_tool(["pick", video, os.path.join(a.out, "slides", "stages"),
                            "--times", ",".join(f"{t:.3f}" for t, _ in stages),
                            "--names", ",".join(n for _, n in stages)] + roi)[-400:])
        if promos:
            print(run_tool(["pick", video, os.path.join(a.out, "其他画面参考"),
                            "--times", ",".join(f"{t:.3f}" for t, _ in promos),
                            "--names", ",".join(n for _, n in promos)] + roi)[-400:])
    for r in resolved:
        tag = "  [推广/其他]" if r["kind"] == "promo" else ""
        print(f"  {r['id']} {r['start_t']:7.2f}-{r['end_t']:7.2f}  main@{r['final_t']:7.2f}  "
              f"stages={len(r['stages'])}  {r['title']}{tag}")


if __name__ == "__main__":
    main()
