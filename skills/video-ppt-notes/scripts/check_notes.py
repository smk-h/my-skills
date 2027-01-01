# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""交付前自检：校验输出目录里的《内容总结.md》《字幕对照.md/.srt》与 slides/ 是否完整一致（纯标准库）。

用法：
  python3 scripts/check_notes.py <输出目录> [--no-transcript] [--slides slides] [--no-coverage]

检查项（错误 → 退出码 1；警告 → 仅提示；INFO → 说明性信息）：
  1. 内容总结.md 存在；所有图片链接指向的文件存在且非空
  2. slides/P*.png 编号连续、无重复；每张主图在文档中被引用；stage / 其他画面参考 中未被引用的图片给出警告
  3. 文档中的页标题（### Pxx）集合 == 主图编号集合
  4. 字幕对照.md 存在；每行带合法时间戳；时间单调不倒退；有 .srt 时条数一致
  5. 口播零遗漏：字幕对照里的每一条（去掉标点 / 空白 / 角色标签后）都必须能在内容总结对应页的引用块（> 开头）
     里找到；标 P00 / 没标页码的条目在全文引用块里找。这是技能的第一规则，之前只能靠人工保证。
"""
import argparse
import glob
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

IMG_RE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
PAGE_HEAD_RE = re.compile(r"^#{2,4}\s*(?:\*\*)?P(\d+)\b", re.M)
ANCHOR_RE = re.compile(r'<a\s+id="p(\d+)"')
TS_RE = re.compile(r"^\*\*\[(\d+:\d+(?:\.\d+)?(?: – \d+:\d+(?:\.\d+)?)?)\]\*\*\s*(.*)$")
PAGE_TAG_RE = re.compile(r"⟨(P\d+)⟩\s*$")
ROLE_RE = re.compile(r"【[^】]*】")
QUOTE_RE = re.compile(r"^\s*>+\s?(.*)$", re.M)


def t2s(ts):
    parts = [float(p) for p in ts.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0.0)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def norm(s):
    """只留字母、数字、汉字：去掉标点、空白、引号、'/'、'——' 等，便于子串匹配。"""
    s = ROLE_RE.sub("", s)
    s = PAGE_TAG_RE.sub("", s)
    return "".join(ch for ch in s if ch.isalnum())


def doc_quotes_by_page(text):
    """内容总结.md → {页码: 该页引用块文本}, 以及全文引用块文本。页 = '### Pxx' 到下一个 ### Pxx 之间。"""
    heads = [(m.start(), int(m.group(1))) for m in PAGE_HEAD_RE.finditer(text)]
    by_page = {}
    for i, (pos, no) in enumerate(heads):
        end = heads[i + 1][0] if i + 1 < len(heads) else len(text)
        sec = text[pos:end]
        quotes = "\n".join(m.group(1) for m in QUOTE_RE.finditer(sec))
        if not quotes.strip():
            quotes = sec          # 该页没有引用块：退而用整节文本（会宽松一些）
        by_page[f"P{no:02d}"] = quotes
    all_quotes = "\n".join(m.group(1) for m in QUOTE_RE.finditer(text))
    return by_page, all_quotes


def check_coverage(text, transcript_lines, errors, infos):
    """字幕对照每条文本 ⊂ 对应页引用块（归一化后）。"""
    by_page, all_quotes = doc_quotes_by_page(text)
    if not all_quotes.strip():
        infos.append("内容总结.md 没有任何引用块（> 开头），口播零遗漏校验按整节文本匹配")
        all_quotes = text
    norm_by_page = {k: norm(v) for k, v in by_page.items()}
    norm_all = norm(all_quotes) if all_quotes is not text else norm(text)
    missing, fallback_pages = [], set()
    for ln in transcript_lines:
        m = TS_RE.match(ln)
        if not m:
            continue
        body = m.group(2)
        ts, rest = m.group(1), body
        pm = PAGE_TAG_RE.search(rest)
        page = pm.group(1) if pm else None
        nt = norm(rest)
        if not nt:
            continue
        if page and page in norm_by_page:
            hay = norm_by_page[page]
            if not by_page[page].strip():
                fallback_pages.add(page)
        else:
            hay = norm_all
        if nt not in hay:
            missing.append((ts, page or "P00", rest.strip()))
    for p in sorted(fallback_pages):
        infos.append(f"{p} 没有引用块，口播零遗漏按整节文本匹配（偏宽松，建议把口播放进 > 引用块）")
    for ts, page, rest in missing[:10]:
        errors.append(f"口播遗漏: [{ts}] {page} {rest[:40]}{'…' if len(rest) > 40 else ''}（内容总结该页引用块里找不到）")
    if len(missing) > 10:
        errors.append(f"口播遗漏：另有 {len(missing) - 10} 条，见字幕对照.md")
    if not missing:
        infos.append("口播零遗漏：字幕对照每条都能在内容总结对应页的引用块里找到")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir")
    ap.add_argument("--slides", default="slides")
    ap.add_argument("--no-transcript", action="store_true", help="不检查字幕对照")
    ap.add_argument("--no-coverage", action="store_true", help="不检查口播零遗漏")
    a = ap.parse_args()
    d = os.path.abspath(a.dir)
    errors, warns, infos = [], [], []
    if not os.path.isdir(d):
        raise SystemExit(f"目录不存在: {d}")

    # 1. 内容总结.md 与图片链接
    notes = os.path.join(d, "内容总结.md")
    text = ""
    if not os.path.isfile(notes):
        errors.append("缺少 内容总结.md")
    else:
        with open(notes, "r", encoding="utf-8") as fp:
            text = fp.read()
        links = [m.group(1) for m in IMG_RE.finditer(text)]
        if not links:
            warns.append("内容总结.md 里没有任何图片链接")
        for lk in links:
            p = os.path.normpath(os.path.join(d, lk.split("#")[0]))
            if not os.path.isfile(p):
                errors.append(f"图片链接不存在: {lk}")
            elif os.path.getsize(p) == 0:
                errors.append(f"图片文件为空: {lk}")
        ref_set = {os.path.normpath(os.path.join(d, lk.split("#")[0])) for lk in links}

    # 2. slides 主图编号
    slides_dir = os.path.join(d, a.slides)
    mains = sorted(glob.glob(os.path.join(slides_dir, "P*.png")))
    nums = []
    for p in mains:
        m = re.match(r"P(\d+)", os.path.basename(p))
        if m:
            nums.append((int(m.group(1)), p))
    ids = [n for n, _ in nums]
    if not ids:
        warns.append(f"{a.slides}/ 下没有 P*.png 主图（若该视频没有 PPT 可忽略）")
    else:
        if len(set(ids)) != len(ids):
            errors.append(f"主图编号重复: {sorted(i for i in set(ids) if ids.count(i) > 1)}")
        start, end = min(ids), max(ids)
        missing = sorted(set(range(start, end + 1)) - set(ids))
        if missing:
            errors.append(f"主图编号不连续，缺: {missing}")
        if start not in (0, 1):
            warns.append(f"主图从 P{start:02d} 开始（通常应为 P01）")
        for _, p in nums:
            if os.path.normpath(p) not in ref_set:
                warns.append(f"主图未被文档引用: {os.path.relpath(p, d)}")
        for p in nums:
            if os.path.getsize(p[1]) < 10_000:
                warns.append(f"主图过小（{os.path.getsize(p[1]) // 1024}KB，可能截到了空白/过渡帧）: {os.path.relpath(p[1], d)}")
        # stage / 其他画面参考 的孤儿图
        for sub in (os.path.join(slides_dir, "stages"), os.path.join(d, "其他画面参考")):
            if os.path.isdir(sub):
                for p in sorted(glob.glob(os.path.join(sub, "*.png")) + glob.glob(os.path.join(sub, "*.jpg"))):
                    if os.path.normpath(p) not in ref_set:
                        warns.append(f"备查图未被文档引用: {os.path.relpath(p, d)}")

        # 3. 页标题与主图一致
        if text:
            heads = sorted({int(x) for x in PAGE_HEAD_RE.findall(text)} | {int(x) for x in ANCHOR_RE.findall(text)})
            only_doc = sorted(set(heads) - set(ids))
            only_img = sorted(set(ids) - set(heads))
            if only_doc:
                errors.append(f"文档有页标题但无对应主图: {[f'P{i:02d}' for i in only_doc]}")
            if only_img:
                errors.append(f"有主图但文档缺对应页标题（### Pxx 或 <a id=\"pxx\">）: {[f'P{i:02d}' for i in only_img]}")
            if not ANCHOR_RE.search(text):
                infos.append("文档没有 <a id=\"pxx\"> 锚点（速查表想用锚点跳转时才需要）")

    # 4. 字幕对照
    if not a.no_transcript:
        tr = os.path.join(d, "字幕对照.md")
        if not os.path.isfile(tr):
            errors.append("缺少 字幕对照.md")
        else:
            with open(tr, "r", encoding="utf-8") as fp:
                lines = [ln.strip() for ln in fp]
            ts_lines = [ln for ln in lines if TS_RE.match(ln)]
            bad = [ln for ln in lines if ln.startswith("**[") and not TS_RE.match(ln)]
            if not ts_lines:
                errors.append("字幕对照.md 没有任何 '**[mm:ss.s – mm:ss.s]**' 格式的字幕行")
            if bad:
                errors.append(f"{len(bad)} 行时间戳格式不合法，如: {bad[0][:60]}")
            last_end = -1.0
            back = 0
            for ln in ts_lines:
                a_, b_ = TS_RE.match(ln).group(1).split(" – ")
                s0, s1 = t2s(a_), t2s(b_)
                if s1 < s0:
                    errors.append(f"字幕结束早于开始: {ln[:60]}")
                if s0 < last_end - 0.05:
                    back += 1
                last_end = max(last_end, s1)
            if back:
                warns.append(f"{back} 条字幕起点早于上一条终点（重叠）")
            srt = os.path.join(d, "字幕对照.srt")
            if os.path.isfile(srt):
                with open(srt, "r", encoding="utf-8-sig") as fp:
                    cues = len(re.findall(r"^\d+\s*$", fp.read(), re.M))
                if cues != len(ts_lines):
                    errors.append(f"字幕对照.srt 有 {cues} 条，与 .md 的 {len(ts_lines)} 条不一致")
            else:
                warns.append("没有 字幕对照.srt（播放器对照用，可选）")
            print(f"字幕对照: {len(ts_lines)} 条")

            # 5. 口播零遗漏
            if text and not a.no_coverage:
                check_coverage(text, ts_lines, errors, infos)

    print(f"目录: {d}")
    for i in infos:
        print(f"  INFO  {i}")
    for w in warns:
        print(f"  WARN  {w}")
    for e in errors:
        print(f"  ERROR {e}")
    if errors:
        print(f"FAIL: {len(errors)} 个错误, {len(warns)} 个警告")
        sys.exit(1)
    print(f"PASS: 0 个错误, {len(warns)} 个警告")


if __name__ == "__main__":
    main()
