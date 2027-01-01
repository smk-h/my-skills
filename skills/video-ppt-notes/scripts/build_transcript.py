# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""把校对后的字幕 JSON 渲染成统一的《字幕对照.md》+《字幕对照.srt》（纯标准库）。

用法：
  python3 scripts/build_transcript.py <segments.json> --out <输出目录> \
      --title "视频标题" [--author 作者] [--source 链接] [--duration 338.22] [--note "校对说明"] \
      [--name 字幕对照] [--timeline events/timeline.json --ppt-pages 13,14,15,...]

segments.json 格式（由 ASR 结果 + 烧录字幕 / 卡片文字校对后整理）：
  [{"t0": 0.0, "t1": 4.1, "role": "面试官", "text": "……", "page": "P01"}, ...]
  role：说话人角色（单一讲解人可省略）；page：对应的 PPT 页码（无则省略，或由 --timeline 自动填）

--timeline 自动归页：按时间段与 events 检测片段（E01、E02…）的最大重叠，把每条字幕归到一个片段；
  --ppt-pages 按顺序列出哪些片段是 PPT（如 "13,14,15,16,17,18"），它们依次编号为 P01、P02…，
  其余片段（片头 / 梗图 / 推广）的字幕标 P00。segments.json 里已写的 page 优先，不被覆盖。

渲染规则：
  - 时间戳 mm:ss.s（超 1 小时 h:mm:ss.s），便于对照播放器进度条
  - 有多个角色时每行带【角色】前缀，SRT 同样带；只有一个角色则都不带；角色按首次出现顺序列出
  - 后一段起点早于前一段终点时自动对齐到前一段终点（ASR 常见轻微重叠），并打印调整条数
"""
import argparse
import json
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def fmt_t(sec):
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec - h * 3600 - m * 60
    return (f"{h}:{m:02d}:{s:04.1f}" if h else f"{m:02d}:{s:04.1f}")


def srt_t(sec):
    ms = int(round(float(sec) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def fmt_duration(sec):
    sec = float(sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec - h * 3600 - m * 60
    parts = (f"{h} 小时 " if h else "") + f"{m} 分 {s:.0f} 秒"
    return f"{parts}（{sec:.2f}s）"


def load_segments(path):
    with open(path, "r", encoding="utf-8") as fp:
        data = json.load(fp)
    if isinstance(data, dict) and "segments" in data:
        data = data["segments"]
    segs = []
    for d in data:
        t0, t1 = float(d["t0"]), float(d["t1"])
        text = str(d.get("text", "")).strip()
        if not text:
            continue
        if t1 <= t0:
            t1 = t0 + 0.5
        segs.append({"t0": t0, "t1": t1, "role": str(d.get("role") or "").strip(), "text": text,
                     "page": str(d.get("page") or "").strip()})
    segs.sort(key=lambda s: s["t0"])
    fixed = 0
    for i in range(1, len(segs)):
        if segs[i]["t0"] < segs[i - 1]["t1"]:
            segs[i]["t0"] = segs[i - 1]["t1"]
            fixed += 1
    for s in segs:
        if s["t1"] <= s["t0"]:
            s["t1"] = s["t0"] + 0.3
    return segs, fixed


def assign_pages(segs, timeline_path, ppt_pages, tag_other="P00"):
    """按时间段与 events 片段（E01、E02…）的最大重叠自动填 page。
    ppt_pages：按顺序是 PPT 的片段号列表（如 [13, 14, 15]）→ 依次编号 P01、P02…；没给就把全部片段按顺序编号。
    segments.json 里已有 page 的条目不动。返回 (自动填了的条数, 落到 tag_other 的条数)。"""
    with open(timeline_path, "r", encoding="utf-8") as fp:
        pages = json.load(fp)["pages"]
    by_no = {int(p["page"]): p for p in pages}
    order = [int(x) for x in ppt_pages] if ppt_pages else sorted(by_no)
    named = [(f"P{i:02d}", by_no[n]) for i, n in enumerate(order, 1) if n in by_no]
    missing = [n for n in order if n not in by_no]
    if missing:
        raise SystemExit(f"--ppt-pages 里的片段号在 timeline 里不存在: {missing}")
    filled = other = 0
    for s in segs:
        if s["page"]:
            continue
        best, best_ov = None, 0.0
        for tag, p in named:
            ov = min(s["t1"], p["end_t"]) - max(s["t0"], p["start_t"])
            if ov > best_ov:
                best, best_ov = tag, ov
        if best:
            s["page"], filled = best, filled + 1
        else:
            s["page"], other = tag_other, other + 1
    return filled, other, [tag for tag, _ in named]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("segments")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--name", default="字幕对照", help="文件名（不含扩展名，默认 字幕对照）")
    ap.add_argument("--title", required=True)
    ap.add_argument("--author", default="")
    ap.add_argument("--source", default="")
    ap.add_argument("--duration", type=float, default=0.0)
    ap.add_argument("--note", default="基于 faster-whisper large-v3 完整转写，并结合原片烧录字幕逐句交叉校对。")
    ap.add_argument("--timeline", help="events 输出的 timeline.json：按时间段重叠自动填每条字幕的 page")
    ap.add_argument("--ppt-pages", help="哪些检测片段（E 号）是 PPT，按顺序，如 13,14,15,16,17,18,19,20,21,22")
    ap.add_argument("--p00", default="P00", help="不落在任何 PPT 片段里的字幕标的页码（默认 P00）")
    a = ap.parse_args()

    segs, fixed = load_segments(a.segments)
    if not segs:
        raise SystemExit("segments 为空")
    if a.timeline:
        ppt_pages = [int(x) for x in a.ppt_pages.replace("，", ",").split(",") if x.strip()] if a.ppt_pages else None
        filled, other, tags = assign_pages(segs, a.timeline, ppt_pages, a.p00)
        print(f"自动归页：{filled} 条按时间段重叠归入 {'、'.join(tags)}，{other} 条不在 PPT 片段内标 {a.p00}")
    roles = list(dict.fromkeys(s["role"] for s in segs if s["role"]))
    multi = len(roles) > 1
    os.makedirs(a.out, exist_ok=True)

    lines = [f"# {a.name}：《{a.title}》", ""]
    meta = []
    if a.author:
        meta.append(f"- **作者**：{a.author}")
    if a.duration:
        meta.append(f"- **时长**：{fmt_duration(a.duration)}")
    if a.source:
        meta.append(f"- **来源**：{a.source}")
    meta.append(f"- **说明**：{a.note}")
    if multi:
        meta.append(f"- **角色**：{'、'.join('【' + r + '】' for r in roles)}（按内容语境推断）")
    lines += meta + ["", "---", ""]
    for s in segs:
        tag = f"【{s['role']}】" if (multi and s["role"]) else ""
        page = f" ⟨{s['page']}⟩" if s["page"] else ""
        lines.append(f"**[{fmt_t(s['t0'])} – {fmt_t(s['t1'])}]** {tag}{s['text']}{page}")
        lines.append("")
    with open(os.path.join(a.out, a.name + ".md"), "w", encoding="utf-8", newline="\n") as fp:
        fp.write("\n".join(lines))

    # SRT 带 BOM：Windows 下部分播放器对无 BOM 的中文 SRT 按 GBK 解码会乱码
    with open(os.path.join(a.out, a.name + ".srt"), "w", encoding="utf-8-sig", newline="\r\n") as fp:
        for i, s in enumerate(segs, 1):
            tag = f"【{s['role']}】" if (multi and s["role"]) else ""
            fp.write(f"{i}\n{srt_t(s['t0'])} --> {srt_t(s['t1'])}\n{tag}{s['text']}\n\n")
    print(f"{len(segs)} 条 → {os.path.join(a.out, a.name + '.md')} / .srt"
          + (f"（调整了 {fixed} 处时间重叠）" if fixed else "")
          + (f"，角色：{'、'.join(roles)}" if multi else ""))


if __name__ == "__main__":
    main()
