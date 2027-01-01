# /// script
# requires-python = ">=3.9"
# dependencies = [
#   "opencv-python-headless>=4.8",
#   "numpy>=1.23",
#   "imageio-ffmpeg>=0.4.9",
# ]
# ///
"""video-ppt-notes 技能的视频处理工具箱。

子命令：
  doctor   环境自检（依赖、ffmpeg、ASR 模型、GPU）
  probe    读取视频规格（宽高 / fps / 时长 / 帧数），JSON 输出
  audio    抽取 16kHz 单声道 wav（供 ASR）
  events   两级变化检测：翻页切换 + 页内元素出现 → timeline.json + 总览拼图
  pick     按帧号 / 时间精确抽帧，可裁剪 ROI、可画坐标网格；--jpg 直接出小图供目视核对
  subs     烧录字幕带切分 → 每条字幕最静帧条图 + 纵向拼接核对图（--range 只扫有字幕的片段）
  sheet    把一组图片拼成带标签的 JPG 总览图（自动控制在 500KB 内）
  asr-sentences  ASR JSON → 按标点分句并给出词级起止时间（整理字幕对照的骨架）
  ocr      （可选，需 rapidocr）图片 OCR → JSON / TXT

用法：
  uv run scripts/video_tools.py <cmd> ...        # 依赖自动安装
  python3 scripts/video_tools.py <cmd> ...       # 依赖已装好的解释器

页号约定：events 输出里的 E01、E02… 是"检测片段号"（含片头 / 梗图 / 推广等非 PPT 画面），
交付文档里的 P01、P02… 是你筛选后的 PPT 页号，两套编号不对应，用 --ppt-pages 建立映射。

路径约定：所有图片读写都走 imdecode/imencode，含中文的目录也能用。
"""
import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import deque

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


# ----------------------------------------------------------------------------
# 通用工具
# ----------------------------------------------------------------------------

def parse_roi(s, W, H):
    """ROI 字符串 → (x0, y0, x1, y1)。'x0,y0,x1,y1' 为像素（允许负数表示从右/底偏移），
    'x0/y0/x1/y1' 为 0~1 比例。"""
    if not s:
        return None
    s = s.strip()
    if "/" in s:
        parts = [float(p) for p in s.split("/")]
        if len(parts) != 4:
            raise SystemExit(f"ROI 格式错误: {s!r}，应为 x0/y0/x1/y1")
        x0, y0, x1, y1 = parts
        return (int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H))
    parts = [float(p) for p in s.replace(" ", "").split(",")]
    if len(parts) != 4:
        raise SystemExit(f"ROI 格式错误: {s!r}，应为 x0,y0,x1,y1")
    x0, y0, x1, y1 = parts
    x1 = x1 + W if x1 < 0 else x1
    y1 = y1 + H if y1 < 0 else y1
    xa, xb = sorted((int(x0), int(x1)))
    ya, yb = sorted((int(y0), int(y1)))
    return (max(0, xa), max(0, ya), min(W, xb), min(H, yb))


def imread_u(path, flags=None):
    """cv2.imread 在 Windows 下不支持非 ASCII 路径，改用 imdecode。"""
    import cv2
    import numpy as np
    flags = cv2.IMREAD_COLOR if flags is None else flags
    try:
        data = np.fromfile(path, dtype=np.uint8)
    except OSError:
        return None
    if data.size == 0:
        return None
    return cv2.imdecode(data, flags)


def imencode_bytes(img, path, quality=None):
    import cv2
    ext = os.path.splitext(path)[1].lower() or ".png"
    params = []
    if quality is not None and ext in (".jpg", ".jpeg"):
        params = [cv2.IMWRITE_JPEG_QUALITY, int(quality)]
    ok, buf = cv2.imencode(ext, img, params)
    return buf if ok else None


def imwrite_u(path, img, quality=None):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    buf = imencode_bytes(img, path, quality)
    if buf is None:
        return False
    buf.tofile(path)
    return True


def write_jpg_limited(path, img, max_kb=500, quality=88):
    """写 JPG 并控制体积：先降画质（到 50），再按比例缩尺寸，直到 ≤ max_kb。
    目视核对用的图一律走这里——无损 PNG 几百 KB 一张，一次看几张就会撞请求体上限。"""
    import cv2
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    limit = max_kb * 1024
    im, q = img, quality
    buf = imencode_bytes(im, ".jpg", q)
    if buf is None:
        return False
    while buf.nbytes > limit and q > 50:
        q -= 8
        buf = imencode_bytes(im, ".jpg", q)
    for _ in range(4):
        if buf.nbytes <= limit:
            break
        s = max(0.2, (limit / buf.nbytes) ** 0.5 * 0.95)
        im = cv2.resize(im, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        buf = imencode_bytes(im, ".jpg", 60)
    buf.tofile(path)
    return True


def parse_time(s):
    """'mm:ss' / 'h:mm:ss' / 秒数 → 秒。"""
    parts = [float(p) for p in str(s).strip().split(":")]
    while len(parts) < 3:
        parts.insert(0, 0.0)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def fmt_t(sec):
    """秒 → 'mm:ss.s'（超 1 小时用 'h:mm:ss'）。"""
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec - h * 3600 - m * 60
    return f"{h}:{m:02d}:{s:04.1f}" if h else f"{m:02d}:{s:04.1f}"


def _ascii_video_path(p):
    """Windows 下 OpenCV 打不开含中文的路径：优先用 8.3 短路径，不行再建临时 Junction。"""
    ap = os.path.abspath(p)
    try:
        ap.encode("ascii")
        return ap
    except UnicodeEncodeError:
        pass
    if os.name != "nt":
        return ap
    import ctypes
    buf = ctypes.create_unicode_buffer(32768)
    if ctypes.windll.kernel32.GetShortPathNameW(ap, buf, 32768):
        try:
            buf.value.encode("ascii")
            return buf.value
        except UnicodeEncodeError:
            pass
    d = os.path.dirname(ap)
    link = os.path.join(tempfile.gettempdir(), "vpn_j_" + hashlib.md5(d.encode("utf-8")).hexdigest()[:10])
    if not os.path.isdir(link):
        subprocess.run(["cmd", "/c", "mklink", "/J", link, d], capture_output=True)
    if os.path.isdir(link):
        return os.path.join(link, os.path.basename(ap))
    return ap


def open_video(path):
    import cv2
    if not os.path.isfile(path):
        raise SystemExit(f"视频不存在: {path}")
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        alt = _ascii_video_path(path)
        if alt != os.path.abspath(path):
            cap = cv2.VideoCapture(alt)
    if not cap.isOpened():
        raise SystemExit(f"无法打开视频（解码失败）: {path}")
    return cap


def video_spec(cap):
    import cv2
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0) or 30.0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    return {"width": w, "height": h, "fps": round(fps, 3), "frames": n,
            "duration_s": round(n / fps, 3) if n else None}


def read_frame_at(cap, idx, back=10):
    """先 seek 到 idx 前几帧再顺序解码到 idx：避免按关键帧对齐导致的错帧（前一镜头残留）。"""
    import cv2
    start = max(0, idx - back)
    cap.set(cv2.CAP_PROP_POS_FRAMES, start)
    fr = None
    for _ in range(start, idx + 1):
        ok, fr = cap.read()
        if not ok:
            return None
    return fr


def find_ffmpeg():
    """系统 ffmpeg 优先，其次 imageio-ffmpeg 自带的二进制。"""
    p = shutil.which("ffmpeg")
    if p:
        return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def label_bar(text, width, height=24):
    import cv2
    import numpy as np
    bar = np.zeros((height, width, 3), np.uint8)
    cv2.putText(bar, text[:70], (4, height - 7), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (0, 255, 255), 1, cv2.LINE_AA)
    return bar


def build_grid(rows, out_path, cell_w=480, max_bytes=500 * 1024, quality=88):
    """rows: [[(label, img), ...], ...] → 拼成一张带标签的 JPG。
    逐级降质量 / 缩尺寸直到文件 < max_bytes（大 PNG 并发读图会撞请求体上限）。"""
    import cv2
    import numpy as np
    cells_rows = []
    for row in rows:
        cells = []
        for label, im in row:
            h = max(1, int(round(im.shape[0] * cell_w / im.shape[1])))
            im2 = cv2.resize(im, (cell_w, h), interpolation=cv2.INTER_AREA)
            cells.append(np.vstack([label_bar(label, cell_w), im2]))
        cells_rows.append(cells)
    ch = max(c.shape[0] for cells in cells_rows for c in cells)
    ncol = max(len(c) for c in cells_rows)
    sheet_rows = []
    for cells in cells_rows:
        padded = []
        for c in cells:
            if c.shape[0] < ch:
                c = np.vstack([c, np.zeros((ch - c.shape[0], cell_w, 3), np.uint8)])
            padded.append(c)
        while len(padded) < ncol:
            padded.append(np.zeros((ch, cell_w, 3), np.uint8))
        sheet_rows.append(np.hstack(padded))
    sheet = np.vstack(sheet_rows)
    q = quality
    buf = imencode_bytes(sheet, ".jpg", q)
    if buf is not None:
        while buf.nbytes > max_bytes and q > 45:       # 先降画质
            q -= 8
            buf = imencode_bytes(sheet, ".jpg", q)
        for _ in range(4):                              # 还不够就按体积比例缩尺寸
            if buf is None or buf.nbytes <= max_bytes:
                break
            s = max(0.2, (max_bytes / buf.nbytes) ** 0.5 * 0.95)
            sheet = cv2.resize(sheet, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            buf = imencode_bytes(sheet, ".jpg", 60)
    if buf is None:
        raise SystemExit(f"拼图编码失败: {out_path}")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    buf.tofile(out_path)
    return os.path.getsize(out_path)


def chunk(seq, n):
    return [seq[i:i + n] for i in range(0, len(seq), n)]


def _pct(x):
    return "n/a" if x is None else f"{x * 100:.0f}%"


# ----------------------------------------------------------------------------
# doctor
# ----------------------------------------------------------------------------

def cmd_doctor(a):
    import platform
    print(f"python   : {platform.python_version()} ({platform.system()} {platform.machine()})")
    try:
        import cv2
        print(f"opencv   : {cv2.__version__}")
    except Exception as e:
        print(f"opencv   : 缺失 ({e})")
    try:
        import numpy as np
        print(f"numpy    : {np.__version__}")
    except Exception as e:
        print(f"numpy    : 缺失 ({e})")
    ff = find_ffmpeg()
    print(f"ffmpeg   : {ff or '缺失'}{'  (PATH)' if shutil.which('ffmpeg') else '  (imageio-ffmpeg 自带)' if ff else ''}")
    for tool in ("uv", "uvx", "yt-dlp", "cnb"):
        print(f"{tool:<9}: {shutil.which(tool) or '缺失'}")
    try:
        import faster_whisper
        print(f"faster-whisper: {faster_whisper.__version__}（当前解释器可直接跑 ASR）")
    except Exception:
        print("faster-whisper: 当前解释器未装；ASR 请用 `uv run scripts/run_asr.py`（自带依赖声明）")
    model_dir = os.environ.get("WHISPER_MODEL")
    print(f"WHISPER_MODEL: {model_dir or '未设置'}")
    print(f"HF_ENDPOINT  : {os.environ.get('HF_ENDPOINT') or '未设置（国内下载模型建议 https://hf-mirror.com）'}")
    try:
        import rapidocr  # noqa: F401
        print("rapidocr : 已安装（ocr 子命令可用）")
    except Exception:
        try:
            import rapidocr_onnxruntime  # noqa: F401
            print("rapidocr : 已安装 rapidocr_onnxruntime（ocr 子命令可用）")
        except Exception:
            print("rapidocr : 未安装（ocr 子命令需 `uv run --with rapidocr_onnxruntime ...`）")
    try:
        import ctranslate2
        n = ctranslate2.get_cuda_device_count()
        print(f"cuda devices : {n}（ASR 脚本会自动选择）")
    except Exception:
        print("cuda devices : ctranslate2 未安装")
    if shutil.which("nvidia-smi"):
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            print(f"gpu      : {r.stdout.strip().splitlines()[0]}")


# ----------------------------------------------------------------------------
# probe
# ----------------------------------------------------------------------------

def cmd_probe(a):
    cap = open_video(a.video)
    spec = video_spec(cap)
    cap.release()
    spec["file"] = os.path.abspath(a.video)
    spec["size_mb"] = round(os.path.getsize(a.video) / 1048576, 2)
    print(json.dumps(spec, ensure_ascii=False, indent=2))


# ----------------------------------------------------------------------------
# audio
# ----------------------------------------------------------------------------

def cmd_audio(a):
    ff = find_ffmpeg()
    if not ff:
        raise SystemExit("找不到 ffmpeg：请安装 ffmpeg，或通过 uv run 运行本脚本（自带 imageio-ffmpeg）")
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    cmd = [ff, "-y", "-v", "error", "-i", a.video, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", a.out]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or not os.path.isfile(a.out) or os.path.getsize(a.out) < 1000:
        if "does not contain any stream" in (r.stderr or ""):
            raise SystemExit("该视频没有音轨（无声视频无法转写）")
        raise SystemExit(f"抽取音频失败:\n{r.stderr[-2000:]}")
    print(json.dumps({"wav": os.path.abspath(a.out), "bytes": os.path.getsize(a.out)}, ensure_ascii=False))


# ----------------------------------------------------------------------------
# events：两级变化检测
# ----------------------------------------------------------------------------

def _intervals(flag, gap):
    """布尔序列 → 区间列表 [[i0, i1], ...]（索引间隔 ≤ gap 的合并）。"""
    import numpy as np
    ivs = []
    for i in np.flatnonzero(flag):
        i = int(i)
        if ivs and i - ivs[-1][1] <= gap:
            ivs[-1][1] = i
        else:
            ivs.append([i, i])
    return ivs


def _locate_cut(cap, f_lo, f_hi, box, size, tau, frac):
    """在 [f_lo, f_hi] 内逐帧找第一个"与前一帧相比跳变块占比 ≥ frac"的帧（硬切点），返回其前一帧号；没有则 None。
    用块平均缩略图比较（与鲁棒模式一致），动画闪烁不会误触发。"""
    import cv2
    import numpy as np
    x0, y0, x1, y1 = box
    dw_, dh_ = size
    start = max(0, f_lo - 10)
    cap.set(cv2.CAP_PROP_POS_FRAMES, start)
    prev = None
    for f in range(start, f_hi + 1):
        ok, fr = cap.read()
        if not ok:
            return None
        if f < f_lo:
            continue
        g = cv2.GaussianBlur(cv2.resize(cv2.cvtColor(fr[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY), (dw_, dh_),
                                        interpolation=cv2.INTER_AREA).astype(np.float32), (3, 3), 0)
        if prev is not None and float(np.mean(np.abs(g - prev) > tau)) >= frac:
            return f - 1
        prev = g
    return None


def _growth_stages(FG, F, s0, s1, fps, first_f, pause_s=0.4, max_pauses=4, min_growth=0.002, dw=320, dh=160):
    """页内"内容增长曲线"→ 阶段图候选。不解析版面，只看正文区前景像素数随时间的增长：

      - 页面刚稳定时内容量还接近 0 = 标题态（正文未开始）；
      - 曲线首次到达 25% / 50% / 75% = 均匀的进度点；
      - 曲线停顿（≥ pause_s 不增长）= 一个元素刚打完、下一个还没开始。打字机逐字出现本身就有
        节奏和标点停顿，所以只取最长的 max_pauses 个，并把时长写进标签，长的更可能是段落 / 元素边界。

    每页最多 1 + 3 + max_pauses 个候选，对打字机文字、逐条出现的要点、擦入 / 弹出的配图都成立；
    候选给到后由人在 stages 图上挑有意义的。
    FG 为逐采样的前景像素数，s0..s1 为该页采样区间。返回 stages=[{f, t, desc}]（按时间排序）。"""
    import numpy as np
    g = FG[s0:s1 + 1].astype(np.float64)
    if len(g) < 4:
        return []
    g0, g1 = float(g[0]), float(g[-1])
    if (g1 - g0) < min_growth * dw * dh:
        return []                           # 页内基本没有新内容
    u = np.clip((g - g0) / (g1 - g0), 0.0, 1.0)
    n = len(u)
    stages = []
    # 标题态：刚稳定时内容 < 5%，且 0.3s 后才开始增长
    i_first = int(np.searchsorted(F, first_f)) - s0
    if 0 <= i_first < n and u[i_first] < 0.05:
        i_grow = int(np.argmax(u > 0.05))
        if i_grow > i_first and (F[s0 + i_grow] - F[s0 + i_first]) >= 0.3 * fps:
            stages.append({"f": int(F[s0 + i_first]), "t": round(float(F[s0 + i_first]) / fps, 2),
                           "desc": "标题态，正文未开始", "tag": "TITLE", "rank": 0})
    # 里程碑：首次到达 25% / 50% / 75%
    for q in (0.25, 0.5, 0.75):
        k = int(np.argmax(u >= q))
        if u[k] >= q:
            stages.append({"f": int(F[s0 + k]), "t": round(float(F[s0 + k]) / fps, 2),
                           "desc": f"内容达到 {int(q * 100)}%", "tag": f"{int(q * 100)}%", "rank": 2})
    # 停顿：u 在一段采样内不增长（容差 1%），处于 8%～95% 之间；只取最长的几个
    tol = 0.01
    pauses = []
    i = 0
    while i < n:
        j = i
        while j + 1 < n and u[j + 1] - u[i] <= tol:
            j += 1
        dur = (F[s0 + j] - F[s0 + i]) / fps
        if j > i and dur >= pause_s and 0.08 <= u[i] <= 0.95:
            pauses.append((dur, (i + j) // 2))
        i = j + 1
    for dur, k in sorted(pauses, reverse=True)[:max_pauses]:
        stages.append({"f": int(F[s0 + k]), "t": round(float(F[s0 + k]) / fps, 2),
                       "desc": f"停顿 {dur:.1f}s", "tag": f"PAUSE {dur:.1f}s", "rank": 1})
    stages.sort(key=lambda s: (s["t"], s["rank"]))
    # 去重：0.5s 内只留一个，优先级 标题态 > 停顿 > 里程碑
    out = []
    for s in stages:
        if out and s["t"] - out[-1]["t"] < 0.5:
            if s["rank"] < out[-1]["rank"]:
                out[-1] = s
            continue
        out.append(s)
    for s in out:
        s.pop("rank", None)
    return out


def cmd_events(a):
    import cv2
    import numpy as np
    cap = open_video(a.video)
    spec = video_spec(cap)
    cap.release()
    fps, W, H = spec["fps"], spec["width"], spec["height"]
    roi = parse_roi(a.roi, W, H) or (0, 0, W, H)
    troi = parse_roi(a.title_roi, W, H) if a.title_roi else None
    step = max(1, a.step)
    x0, y0, x1, y1 = roi
    dw = a.downscale
    dh = max(8, int(round((y1 - y0) * dw / (x1 - x0))))
    K = max(2, int(round(a.baseline * fps / step)))     # 长基线（帧）：抓淡入淡出/打字机这类渐变
    Ks = max(1, K // step)                               # 同上，换算成采样步
    tau = a.tau
    if troi:
        tx0, ty0, tx1, ty1 = troi
        tw = 160
        th_ = max(4, int(round((ty1 - ty0) * tw / (tx1 - tx0))))

    def _scan(anim=None, t_anim=None):
        """流式扫描一遍（不缓存整帧，长视频也不吃内存）。逐帧指标：
          ds/dl = 与上一帧 / K 帧前相比"变化像素"占比（面积）
          rs/rl = 其中"原前景像素向背景色方向变化"的占比 —— 翻页会让旧内容消失，页内动画只会增加内容
                  （前景 = 偏离本帧背景灰度 > fg_th；淡入中的元素是越来越偏离背景，不计入）
          t     = 标题区灰度平均差（给了 --title-roi 时）
        anim / t_anim 为 True 的像素是循环动画（声波、闪烁灯），统计时排除。
        第一遍不排除，同时累计每个像素的"变化次数"，用来求出 anim。"""
        cap_ = open_video(a.video)
        buf, tbuf = deque(maxlen=K), deque(maxlen=K)
        prev = tprev = None
        F, DS, DL, RS, RL, T, FG = [], [], [], [], [], [], []
        chg_count = np.zeros((dh, dw), np.int32)
        tchg_count = np.zeros((th_, tw), np.int32) if troi else None
        n_pairs = 0
        # 标题区对应的行（降采样坐标）：统计页内内容量时排除，标题框不算正文
        t_rows = (max(0, int((troi[1] - y0) * dh / (y1 - y0))), min(dh, int((troi[3] - y0) * dh / (y1 - y0)))) if troi else None
        f = 0
        while True:
            ok, fr = cap_.read()
            if not ok:
                break
            if f % step == 0:
                g = cv2.resize(cv2.cvtColor(fr[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY), (dw, dh),
                               interpolation=cv2.INTER_AREA).astype(np.int16)
                dist = np.abs(g - int(np.median(g)))
                fgm = dist > a.fg_th
                # 页内内容量：正文区域的前景像素数（打字机 / 逐条出现 / 配图擦入都表现为这条曲线的增长）
                FG.append(int(fgm.sum()) - (int(fgm[t_rows[0]:t_rows[1]].sum()) if t_rows else 0))
                valid = np.ones((dh, dw), bool) if anim is None else ~anim
                nv = max(1, int(valid.sum()))
                ds = dl = rs = rl = t_mad = 0.0
                if prev is not None:
                    gp, fgp, dp = prev
                    ch = np.abs(g - gp) > tau
                    if anim is None:
                        chg_count += ch
                    n_pairs += 1
                    chv = ch & valid
                    ds = float(chv.sum()) / nv
                    rs = float((chv & fgp & (dist < dp)).sum()) / nv
                if len(buf) == K:
                    gl, fgl, dlb = buf[0]
                    chlv = (np.abs(g - gl) > tau) & valid
                    dl = float(chlv.sum()) / nv
                    # "内容消失"：K 帧前是前景、一直静止到上一帧、现在向背景色方向变了
                    # （流动方块 / 闪烁灯消失前并不静止，不计；页内出现只增不减，不计）
                    stable_before = (np.abs(gp - gl) <= tau) if prev is not None else np.zeros_like(chlv)
                    rl = float((chlv & fgl & (dist < dlb) & stable_before).sum()) / nv
                if troi:
                    tg = cv2.resize(cv2.cvtColor(fr[ty0:ty1, tx0:tx1], cv2.COLOR_BGR2GRAY), (tw, th_),
                                    interpolation=cv2.INTER_AREA).astype(np.float32)
                    tvalid = np.ones((th_, tw), bool) if t_anim is None else ~t_anim
                    ntv = max(1, int(tvalid.sum()))
                    if tprev is not None:
                        if t_anim is None:
                            tchg_count += np.abs(tg - tprev) > tau
                        t_mad = float((np.abs(tg - tprev) * tvalid).sum()) / ntv
                    if len(tbuf) == K:
                        t_mad = max(t_mad, float((np.abs(tg - tbuf[0]) * tvalid).sum()) / ntv)
                    tprev = tg
                    tbuf.append(tg)
                buf.append((g, fgm, dist))
                prev = (g, fgm, dist)
                F.append(f)
                DS.append(ds)
                DL.append(dl)
                RS.append(rs)
                RL.append(rl)
                T.append(t_mad)
            f += 1
        cap_.release()
        return (np.array(F), np.array(DS), np.array(DL), np.array(RS), np.array(RL), np.array(T),
                chg_count, tchg_count, n_pairs, np.array(FG, dtype=np.int64))

    F, DS, DL, RS, RL, T, chg_count, tchg_count, n_pairs, FG = _scan()
    if len(F) < 3:
        raise SystemExit("视频太短或没有可解码的帧")

    def _scan_thumb(anim=None, t_anim=None):
        """鲁棒模式（板内有大量循环 / 漂移动画时）：把 ROI 缩成 ~64 宽的"块平均缩略图"（每像素≈15×15 块均值），
        声波闪烁、压缩颗粒在块内被平均掉，只有大结构变化（标题换字、卡片整体替换）才让块均值明显跳变。
        每 rs_step 帧采样一次；ds = 与上一采样比、dl = 与 K 个采样前比（不重叠窗口）的"跳变块占比"。
        返回的 F 是采样帧号，下游把"一个采样"当作一个采样步。"""
        cap_ = open_video(a.video)
        rs_step = max(1, int(round(a.sample_s * fps)))
        K_ = max(2, int(round(a.baseline * fps / rs_step)))
        buf, tbuf = deque(maxlen=K_), (deque(maxlen=K_) if troi else None)
        prev = tprev = None
        if anim is None:
            valid = None
        else:   # 320 宽分析得到的动画遮蔽 → 缩到缩略图尺寸
            valid = cv2.resize(anim.astype(np.uint8), (dw, dh), interpolation=cv2.INTER_NEAREST).astype(bool) == 0
        nv = 1 if valid is None else max(1, int(valid.sum()))
        F_, DS, DL, RS, RL, DT = [], [], [], [], [], []
        f = 0
        while True:
            ok, fr = cap_.read()
            if not ok:
                break
            if f % rs_step == 0:
                g = cv2.resize(cv2.cvtColor(fr[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY), (dw, dh),
                               interpolation=cv2.INTER_AREA).astype(np.float32)
                g = cv2.GaussianBlur(g, (3, 3), 0)
                dist = np.abs(g - float(np.median(g)))
                fgm = dist > a.thumb_fg
                ds = dl = rs = rl = dt = 0.0
                if prev is not None:
                    gp, fgp, dp = prev
                    ch = np.abs(g - gp) > a.thumb_tau
                    if valid is not None:
                        ch = ch & valid
                    ds = float(ch.sum()) / nv
                    rs = float((ch & fgp & (dist < dp)).sum()) / nv
                if len(buf) == K_:
                    gl, fgl, dlb = buf[0]
                    chl = np.abs(g - gl) > a.thumb_tau
                    if valid is not None:
                        chl = chl & valid
                    dl = float(chl.sum()) / nv
                    stable_before = (np.abs(gp - gl) <= a.thumb_tau // 2) if prev is not None else np.zeros_like(chl)
                    rl = float((chl & fgl & (dist < dlb) & stable_before).sum()) / nv
                if troi:
                    tg = cv2.resize(cv2.cvtColor(fr[ty0:ty1, tx0:tx1], cv2.COLOR_BGR2GRAY), (16, 8),
                                    interpolation=cv2.INTER_AREA).astype(np.float32)
                    if tprev is not None:
                        dt = float(np.mean(np.abs(tg - tprev)))
                    if len(tbuf) == K_:
                        dt = max(dt, float(np.mean(np.abs(tg - tbuf[0]))))
                    tprev = tg
                    tbuf.append(tg)
                buf.append((g, fgm, dist))
                prev = (g, fgm, dist)
                F_.append(f)
                DS.append(ds)
                DL.append(dl)
                RS.append(rs)
                RL.append(rl)
                DT.append(dt)
            f += 1
        cap_.release()
        return (np.array(F_), np.array(DS), np.array(DL), np.array(RS), np.array(RL), np.array(DT), rs_step, K_)

    # 循环动画遮蔽：像素在 > anim_freq 的帧里发生变化 → 判为循环动画（翻页/元素出现只改某像素一次，≈0.1%）。
    # 噪声底线（ds 中位数）明显不为零时自动启用（干净录屏 p50≈0；手持抖动会遮蔽过多而被 --mask-max 否决），
    # 再扫一遍只看未遮蔽像素。判断用绝对值，不跟随用户调高的 --reveal-th。
    mask_note = "未遮蔽"
    noisy = float(np.percentile(DS, 50)) >= 0.0015
    anim = t_anim = None
    if (a.mask == "on" or (a.mask == "auto" and noisy)) and n_pairs:
        anim = (chg_count / n_pairs) > a.anim_freq
        t_anim = ((tchg_count / n_pairs) > a.anim_freq) if troi else None
        frac = float(anim.mean())
        if frac >= a.mask_max:
            mask_note = f"循环动画像素占 {frac:.0%}，超过 --mask-max，忽略遮蔽"
            anim = t_anim = None
        else:
            mask_note = f"已遮蔽循环动画像素 {frac:.0%}" + (f"（标题区 {float(t_anim.mean()):.0%}）" if troi else "")

    # 鲁棒模式：板内有大量循环/漂移动画时，逐帧差分的噪声压不下去，改用块平均缩略图比较
    robust = a.robust == "on" or (a.robust == "auto" and (noisy or anim is not None))
    unit = step                      # 下游"一个采样步"对应的原始帧数
    K_units = Ks
    if robust:
        dw, dh = a.thumb_w, max(8, int(round((y1 - y0) * a.thumb_w / (x1 - x0))))
        F, DS, DL, RS, RL, T, unit, K_units = _scan_thumb(anim, t_anim)
        FG = None                         # 缩略图模式下没有逐像素前景，不做增长曲线分析
        mask_note += f" + 块平均缩略图({dw}x{dh}, 每{a.sample_s}s采样)"
        if len(F) < 3:
            raise SystemExit("视频太短，不够 3 个采样点")
    merge_gap = max(1, int(round(a.merge_gap * fps / unit)))
    min_pf = 0.0 if robust else a.min_plateau * fps
    merge_tr = 1 if robust else Ks

    M = np.maximum(DS, DL)
    R = np.maximum(RS, RL)
    if robust:
        # 鲁棒模式：翻页 = 长基线结构差大（整板替换） 或 "原本静止的内容消失"（只换部分面板）
        page_flag = (DL >= a.page_th) | (RL >= a.removed_th)
        if troi:
            page_flag = page_flag | (T >= a.title_th)
    elif troi:
        # 标题区是翻页的权威信号；大面积变化只有整个画面都换了（片头/片尾/切到真人）才算翻页
        page_flag = (T >= a.title_th) | (M >= a.scene_th)
    else:
        page_flag = (M >= a.page_th) | (R >= a.removed_th)
    reveal_flag = M >= a.reveal_th

    trans = _intervals(page_flag, merge_tr)
    bounds, prev_end = [], 0
    for i0, i1 in trans:
        bounds.append((prev_end, i0 - 1, (i0, i1)))
        prev_end = i1 + 1
    bounds.append((prev_end, len(F) - 1, None))

    rel_all = _intervals(reveal_flag, merge_gap)
    pages, next_trans = [], []
    for pi, (ra, rb, tr_next) in enumerate(bounds, 1):
        if rb < ra:
            continue
        rel = [iv for iv in rel_all if iv[0] >= ra and iv[1] <= rb]
        busy = reveal_flag.copy()
        plateau_rows, cur = [], None
        for i in range(ra, rb + 1):
            if not busy[i]:
                cur = [i, i] if cur is None else [cur[0], i]
            elif cur is not None:
                plateau_rows.append(cur)
                cur = None
        if cur is not None:
            plateau_rows.append(cur)
        plateaus = [[int(F[p0]), int(F[p1])] for p0, p1 in plateau_rows if F[p1] - F[p0] >= min_pf]

        def rep(pl):
            fa, fb = pl
            if robust:
                return int(fb - 3)              # 鲁棒模式：取该稳定窗口的末帧
            return int(fa + min((fb - fa) // 2, round(0.3 * fps)))

        def rep_first(pl):
            if robust:
                return int(pl[0])           # 鲁棒模式：第一个稳定采样点本身
            return rep(pl)

        def next_plateau_after(fr_):
            for pl in plateaus:
                if pl[0] > fr_:
                    return rep(pl)
            return None

        reveals = []
        for i0, i1 in rel:
            a_f, e_f = int(F[i0]), int(F[i1])
            rf = next_plateau_after(e_f)
            if rf is None:
                rf = min(int(F[rb]), e_f + int(round(0.2 * fps)))
            peak = float(M[i0:i1 + 1].max())
            pre_f = max(int(F[ra]), a_f - (unit if robust else 2))
            reveals.append({"a_f": a_f, "b_f": e_f, "t0": round(a_f / fps, 2), "t1": round(e_f / fps, 2),
                            "pre_f": pre_f, "pre_t": round(pre_f / fps, 2),
                            "peak": round(peak, 4), "major": bool(peak >= a.major_th),
                            "rep_f": rf, "rep_t": round(rf / fps, 2)})
        stable = bool(plateaus)
        if plateaus:
            first_f, final_f = rep_first(plateaus[0]), rep(plateaus[-1])
        else:
            first_f = int(F[ra]) + int(round(0.1 * fps))
            final_f = max(first_f, int(F[rb]) - int(round(0.2 * fps)))
        pages.append({"page": pi, "start_f": int(F[ra]), "end_f": int(F[rb]),
                      "start_t": round(float(F[ra]) / fps, 2), "end_t": round(float(F[rb]) / fps, 2),
                      "first_f": first_f, "first_t": round(first_f / fps, 2),
                      "final_f": final_f, "final_t": round(final_f / fps, 2),
                      "stable": stable, "short": bool(F[rb] - F[ra] < 0.5 * fps),
                      "final_refined": False,
                      "plateaus": plateaus, "reveals": reveals})
        next_trans.append(tr_next)

    # 鲁棒模式细化：翻页是在 K 个采样的窗口里"某处"发生的，页尾稳定采样最多早于真正转场 0.8s。
    # 先在窗口内找第一个"0.2s 内变化 ≥ refine_th"的采样 j，再在其前一个采样间隔内逐帧定位硬切（相邻两帧变化 ≥8%），
    # 取切点前一帧作为末帧 → 主图是转场开始前的最后一刻，不会漏掉翻页前最后一秒才出现的结论框。
    if robust:
        cap_c = open_video(a.video)
        for pg, tr in zip(pages, next_trans):
            if not tr:
                continue
            i0, i1 = tr
            for j in range(max(1, i0 - K_units + 1), i1 + 1):
                if DS[j] >= a.refine_th:
                    f_hi, f_lo = int(F[j]), int(F[j - 1])
                    cut = _locate_cut(cap_c, f_lo, f_hi, (x0, y0, x1, y1), (dw, dh), a.thumb_tau, a.cut_frac)
                    cand = cut if cut is not None else f_lo
                    if cand > pg["final_f"] and cand <= int(F[i0]):
                        pg["final_f"] = cand
                        pg["final_t"] = round(cand / fps, 2)
                        pg["final_refined"] = True
                    break
        cap_c.release()

    # 页内内容增长曲线 → 阶段图候选（标题态 / 停顿点 / 25-50-75%）：打字机、逐条出现的要点、配图擦入都适用，
    # 不依赖版面；候选给到后由人在 stages 图上挑有意义的（通常是"一个段落 / 一个元素刚打完"的那些）
    for pg in pages:
        pg["stages"] = []
        rv = pg["reveals"]
        if not (a.growth and FG is not None and len(FG) == len(F)):
            continue
        # 只看"有稳定段、没有大面积变化"且增长过程 ≥ 3s 的页
        if not pg["stable"] or any(r["major"] for r in rv):
            continue
        s0 = int(np.searchsorted(F, pg["start_f"]))
        s1 = min(len(F) - 1, int(np.searchsorted(F, pg["final_f"], side="right")) - 1)
        if s1 - s0 < 3 * fps:
            continue
        pg["stages"] = _growth_stages(FG, F, s0, s1, fps, pg["first_f"], pause_s=a.pause, dw=dw, dh=dh)

    # 第二遍：按帧号精确抽 first/final，算页内变化面积 / 标题是否变过，拼总览
    cap.release()
    cap = open_video(a.video)
    out_dir = a.out
    os.makedirs(out_dir, exist_ok=True)
    first_imgs, final_imgs = {}, {}

    def roi_gray(fr_, box, size):
        bx0, by0, bx1, by1 = box
        return cv2.resize(cv2.cvtColor(fr_[by0:by1, bx0:bx1], cv2.COLOR_BGR2GRAY), size,
                          interpolation=cv2.INTER_AREA)

    for pg in pages:
        for key, store in (("first_f", first_imgs), ("final_f", final_imgs)):
            fr = read_frame_at(cap, pg[key])
            if fr is not None:
                store[pg["page"]] = fr[y0:y1, x0:x1].copy()
        gi, gf = first_imgs.get(pg["page"]), final_imgs.get(pg["page"])
        pg["change_area"] = pg["title_chg"] = None
        tau_c = a.thumb_tau if robust else tau
        if gi is not None and gf is not None:
            a_ = roi_gray(gi, (0, 0, x1 - x0, y1 - y0), (dw, dh)).astype(np.int16)
            b_ = roi_gray(gf, (0, 0, x1 - x0, y1 - y0), (dw, dh)).astype(np.int16)
            pg["change_area"] = round(float(np.mean(np.abs(b_ - a_) > tau_c)), 4)
            if troi:
                tx0, ty0, tx1, ty1 = troi
                ta = roi_gray(gi, (tx0 - x0, ty0 - y0, tx1 - x0, ty1 - y0), (160, 40)).astype(np.float32)
                tb = roi_gray(gf, (tx0 - x0, ty0 - y0, tx1 - x0, ty1 - y0), (160, 40)).astype(np.float32)
                pg["title_chg"] = round(float(np.mean(np.abs(tb - ta))), 2)
        if troi:
            # 标题区没变就不是翻页（大图/结论框出现属于页内动画）
            pg["suspect_merge"] = bool(pg["title_chg"] >= a.title_th)
        else:
            pg["suspect_merge"] = bool((pg["change_area"] or 0) >= a.suspect_area or
                                       any(r["major"] for r in pg["reveals"]))

    transitions = [{"a_f": int(F[i0]), "b_f": int(F[i1]), "t0": round(float(F[i0]) / fps, 2),
                    "t1": round(float(F[i1]) / fps, 2),
                    "peak": round(float(M[i0:i1 + 1].max()), 4)} for i0, i1 in trans]
    top = sorted(((float(m), int(fr_)) for m, fr_ in zip(M, F)), reverse=True)[:40]
    noise = {"ds_p50": round(float(np.percentile(DS, 50)), 5), "ds_p90": round(float(np.percentile(DS, 90)), 5),
             "ds_p99": round(float(np.percentile(DS, 99)), 5), "ds_max": round(float(DS.max()), 4),
             "dl_p90": round(float(np.percentile(DL, 90)), 5),
             "r_p90": round(float(np.percentile(R, 90)), 5), "r_p99": round(float(np.percentile(R, 99)), 5),
             "r_max": round(float(R.max()), 5)}
    if troi:
        noise.update({"t_p90": round(float(np.percentile(T, 90)), 3), "t_max": round(float(T.max()), 3)})
    timeline = {"video": os.path.abspath(a.video), "spec": spec, "roi": list(roi),
                "title_roi": list(troi) if troi else None,
                "params": {"mode": "title" if troi else "area", "page_th": a.page_th, "scene_th": a.scene_th,
                           "removed_th": a.removed_th, "title_th": a.title_th, "reveal_th": a.reveal_th,
                           "major_th": a.major_th, "tau": a.tau, "fg_th": a.fg_th, "baseline_s": a.baseline,
                           "mask": mask_note, "anim_freq": a.anim_freq,
                           "step": step, "downscale": dw, "merge_gap_s": a.merge_gap, "min_plateau_s": a.min_plateau},
                "noise": noise, "transitions": transitions, "pages": pages,
                "top_changes": [{"f": fr_, "t": round(fr_ / fps, 2), "frac": round(m, 4)} for m, fr_ in top]}
    with open(os.path.join(out_dir, "timeline.json"), "w", encoding="utf-8") as fp:
        json.dump(timeline, fp, ensure_ascii=False, indent=1)

    sheets = []
    roi_note = roi != (0, 0, W, H)
    if not a.no_sheets:
        rows_all = []
        for pg in pages:
            if pg["page"] in first_imgs and pg["page"] in final_imgs:
                tag = "" if pg["stable"] else " UNSTABLE"
                if pg["suspect_merge"]:
                    tag += " CHECK"
                rows_all.append([
                    (f"E{pg['page']:02d} FIRST {fmt_t(pg['first_t'])} {fmt_t(pg['start_t'])}-{fmt_t(pg['end_t'])} "
                     f"rev={len(pg['reveals'])}{' SHORT' if pg['short'] else ''}",
                     first_imgs[pg["page"]]),
                    (f"E{pg['page']:02d} FINAL {fmt_t(pg['final_t'])} chg={_pct(pg['change_area'])}"
                     + (f" tchg={pg['title_chg']:.0f}" if pg["title_chg"] is not None else "") + tag,
                     final_imgs[pg["page"]])])
        for k, rows in enumerate(chunk(rows_all, a.per), 1):
            p = os.path.join(out_dir, f"overview_{k:02d}.jpg")
            sheets.append((p, build_grid(rows, p, cell_w=a.cell_w, max_bytes=a.max_kb * 1024)))
        if a.stages:
            st_rows = []
            for pg in pages:
                if pg["page"] not in first_imgs:
                    continue
                seg = f"E{pg['page']:02d}"
                if pg["stages"]:
                    # 打字机页：按"标题态 / 每段开始前 / 配图出现前"给阶段候选，比逐帧 reveal 有意义
                    row = [(f"{seg} FIRST {fmt_t(pg['first_t'])}", first_imgs[pg["page"]])]
                    for si, st in enumerate([x for x in pg["stages"] if abs(x["t"] - pg["first_t"]) > 0.1], 1):
                        fr = read_frame_at(cap, st["f"])
                        if fr is not None:
                            row.append((f"{seg} ST{si} {fmt_t(st['t'])} {st.get('tag', '')}", fr[y0:y1, x0:x1].copy()))
                    if pg["page"] in final_imgs:
                        row.append((f"{seg} FINAL {fmt_t(pg['final_t'])}", final_imgs[pg["page"]]))
                    st_rows.extend(chunk(row, a.stage_cols))
                    continue
                rv = pg["reveals"]
                if not rv:
                    continue
                if len(rv) > a.max_stages:          # 打字机这类大量小事件：均匀抽样
                    idx = sorted(set(int(round(i)) for i in np.linspace(0, len(rv) - 1, a.max_stages)))
                    rv = [rv[i] for i in idx]
                row = [(f"{seg} FIRST {fmt_t(pg['first_t'])}", first_imgs[pg["page"]])]
                for si, r in enumerate(rv, 1):
                    if r["major"]:
                        fr = read_frame_at(cap, r["pre_f"])
                        if fr is not None:
                            row.append((f"{seg} PRE-major {fmt_t(r['pre_t'])}",
                                        fr[y0:y1, x0:x1].copy()))
                    fr = read_frame_at(cap, r["rep_f"])
                    if fr is not None:
                        row.append((f"{seg} S{si} {fmt_t(r['rep_t'])} "
                                    f"{_pct(r['peak'])}{' MAJOR' if r['major'] else ''}",
                                    fr[y0:y1, x0:x1].copy()))
                if pg["page"] in final_imgs:
                    row.append((f"{seg} FINAL {fmt_t(pg['final_t'])}", final_imgs[pg["page"]]))
                st_rows.extend(chunk(row, a.stage_cols))
            for k, rows in enumerate(chunk(st_rows, a.stage_rows), 1):
                p = os.path.join(out_dir, f"stages_{k:02d}.jpg")
                sheets.append((p, build_grid(rows, p, cell_w=a.stage_w, max_bytes=a.max_kb * 1024)))
    cap.release()

    print(f"frames={len(F)} {'windows' if robust else 'sampled'}, {len(pages)} segments, {len(transitions)} transitions, "
          f"{sum(len(p['reveals']) for p in pages)} reveals  (mode={'title' if troi else 'area'}, {mask_note})")
    print(f"noise: ds p50={noise['ds_p50']:.4f} p90={noise['ds_p90']:.4f} p99={noise['ds_p99']:.4f} | "
          f"dl p90={noise['dl_p90']:.4f} | removed p90={noise['r_p90']:.4f} p99={noise['r_p99']:.4f} max={noise['r_max']:.4f}"
          + (f" | title p90={noise['t_p90']:.2f} max={noise['t_max']:.2f}" if troi else ""))
    if noise["ds_p50"] >= a.reveal_th and not robust:
        print(f"提示: 帧间变化的噪声底线(p50={noise['ds_p50']:.4f}) 已不低于 reveal_th={a.reveal_th}，"
              f"页面会被判为全程有事件；请提高 --reveal-th/--page-th 或 --tau（手持拍摄噪声大时）。")
    gaps_ts = []
    for i in range(1, len(pages)):
        g0, g1 = pages[i - 1]["end_t"], pages[i]["start_t"]
        if g1 - g0 >= 1.0:
            gaps_ts.append(f"{fmt_t(g0)}-{fmt_t(g1)}")
    if gaps_ts:
        print("提示: 以下时间段没有生成片段（画面持续运动 / 滚动，被归入转场），用 pick 抽帧确认内容："
              + "、".join(gaps_ts))
    if roi_note:
        print("提示: overview / stages 单元格按 --roi 裁剪，看不到 ROI 之外的内容；核对底部文字 / 配图请用 pick 抽全幅。")
    for pg in pages:
        flags = ""
        if not pg["stable"]:
            flags += "  [无稳定段]"
        if pg["short"]:
            flags += "  [过短]"
        if pg["suspect_merge"]:
            flags += "  [页内变化大，可能含翻页：看 stages 图核对]"
        print(f"  E{pg['page']:02d} {fmt_t(pg['start_t'])}-{fmt_t(pg['end_t'])}  "
              f"first={fmt_t(pg['first_t'])} final={fmt_t(pg['final_t'])}  "
              f"chg={_pct(pg['change_area'])}"
              + (f" tchg={pg['title_chg']:.0f}" if pg["title_chg"] is not None else "")
              + f" rev={len(pg['reveals'])}{flags}")
        if pg["stages"]:
            print("       阶段图候选：" + " | ".join(f"{fmt_t(s['t'])} {s['desc']}" for s in pg["stages"]))
    for p, sz in sheets:
        print(f"  sheet {p} {sz / 1024:.0f}KB")
    print(f"timeline: {os.path.join(out_dir, 'timeline.json')}")


# ----------------------------------------------------------------------------
# pick
# ----------------------------------------------------------------------------

def draw_grid(img, step=50, big=100):
    import cv2
    im = img.copy()
    h, w = im.shape[:2]
    for x in range(0, w, step):
        cv2.line(im, (x, 0), (x, h), (0, 255, 255) if x % big else (0, 128, 255), 1)
        if x % big == 0:
            cv2.putText(im, str(x), (x + 2, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 255), 1)
    for y in range(0, h, step):
        cv2.line(im, (0, y), (w, y), (0, 255, 255) if y % big else (0, 128, 255), 1)
        if y % big == 0:
            cv2.putText(im, str(y), (2, y - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 255), 1)
    return im


def cmd_pick(a):
    import cv2
    cap = open_video(a.video)
    spec = video_spec(cap)
    fps = spec["fps"]
    idxs = []
    if a.frames:
        idxs += [int(x) for x in a.frames.split(",") if x.strip()]
    if a.times:
        idxs += [int(round(float(x) * fps)) for x in a.times.split(",") if x.strip()]
    if not idxs and a.grid:
        idxs = [int(spec["frames"] // 2) if spec["frames"] else 0]
    seen, uniq = set(), []
    for i in idxs:
        if i not in seen:
            seen.add(i)
            uniq.append(i)
    if not uniq:
        raise SystemExit("请用 --frames / --times 指定帧（或用 --grid 看中间帧坐标）")
    names = [n.strip() for n in a.names.split(",")] if a.names else []
    # --burst：在候选时刻附近连抽 N 帧（间隔 --interval 秒），用于挑光标熄灭 / 人物不眨眼的那一帧
    iv = max(1, int(round(a.interval * fps)))
    plan = []
    for k, fi in enumerate(uniq):
        base = names[k] if k < len(names) else f"f{fi:05d}_t{fi / fps:.2f}"
        for b in range(a.burst):
            fb = fi + b * iv
            plan.append((fb, base if a.burst == 1 else f"{base}_k{b}"))
    roi = parse_roi(a.roi, spec["width"], spec["height"])
    os.makedirs(a.out, exist_ok=True)
    outs = []
    for fi, name in plan:
        fr = read_frame_at(cap, fi)
        if fr is None:
            print(f"  跳过：读不到帧 {fi}", file=sys.stderr)
            continue
        if a.grid:
            imwrite_u(os.path.join(a.out, f"grid_f{fi:05d}.jpg"), draw_grid(fr), 85)
        if roi:
            x0, y0, x1, y1 = roi
            fr = fr[y0:y1, x0:x1]
        if a.scale and a.scale != 1.0:
            fr = cv2.resize(fr, None, fx=a.scale, fy=a.scale, interpolation=cv2.INTER_CUBIC)
        if a.jpg:
            p = os.path.join(a.out, f"{name}.jpg")
            write_jpg_limited(p, fr, a.max_kb, a.quality)
        else:
            p = os.path.join(a.out, f"{name}.png")
            imwrite_u(p, fr)
        outs.append(p)
        print(f"  {p}  frame={fi} t={fmt_t(fi / fps)} size={os.path.getsize(p) // 1024}KB")
    cap.release()
    if not outs:
        raise SystemExit("没有抽到任何帧")
    if a.burst > 1 and not a.no_sheet:
        prefix = os.path.join(a.out, "burst_sheet")
        cmd_sheet_simple([outs[k * a.burst:(k + 1) * a.burst] for k in range(len(uniq))], prefix, a.burst_w)


def cmd_sheet_simple(rows_of_files, out_prefix, cell_w):
    items = [[(os.path.splitext(os.path.basename(f))[0], imread_u(f)) for f in row] for row in rows_of_files]
    items = [[it for it in row if it[1] is not None] for row in items]
    for k, row in enumerate(items, 1):
        p = f"{out_prefix}_{k:02d}.jpg"
        sz = build_grid([row], p, cell_w=cell_w)
        print(f"  sheet {p} {sz / 1024:.0f}KB")


# ----------------------------------------------------------------------------
# subs
# ----------------------------------------------------------------------------

def _auto_band(video, W, H, top=0.82, step=3, spike=12.0, f_lo=0, f_hi=None):
    """在画面底部找字幕带：字幕换行是"整行灰度均值的大突变"（尖峰），而动画 / 人物是持续的小变化。
    统计底部每行"行均值帧差 > spike"的次数，取次数 ≥ 最大值一半的连续行带。找不到返回 None。
    f_lo / f_hi 限定只统计这段帧（--range）。"""
    import cv2
    import numpy as np
    cap = open_video(video)
    y0s = int(top * H)
    prev = None
    counts = np.zeros(H - y0s, np.int32)
    f = 0
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        if f_hi is not None and f >= f_hi:
            break
        if f >= f_lo and f % step == 0:
            g = cv2.cvtColor(fr[y0s:, :], cv2.COLOR_BGR2GRAY).astype(np.int16)
            if prev is not None:
                counts += (np.mean(np.abs(g - prev), axis=1) > spike)
            prev = g
        f += 1
    cap.release()
    if counts.max() == 0:
        return None
    on = counts >= max(3, counts.max() * 0.5)
    best, cur = None, None
    for i, v in enumerate(on):
        if v:
            cur = [i, i] if cur is None else [cur[0], i]
        elif cur is not None:
            if best is None or cur[1] - cur[0] > best[1] - best[0]:
                best = cur
            cur = None
    if cur is not None and (best is None or cur[1] - cur[0] > best[1] - best[0]):
        best = cur
    if best is None or best[1] - best[0] < 8:
        return None
    return (max(0, y0s + best[0] - 8), min(H, y0s + best[1] + 10))


def cmd_subs(a):
    import cv2
    import numpy as np
    cap = open_video(a.video)
    spec = video_spec(cap)
    fps, W, H = spec["fps"], spec["width"], spec["height"]
    cap.release()
    f_lo, f_hi = 0, None
    if a.range:
        r0, r1 = [parse_time(v) for v in a.range.split(",")]
        f_lo, f_hi = int(round(r0 * fps)), int(round(r1 * fps))
    if a.band:
        y0, y1 = [int(v) for v in a.band.split(",")]
    else:
        band = _auto_band(a.video, W, H, f_lo=f_lo, f_hi=f_hi)
        if band:
            y0, y1 = band
            print(f"auto band: y={y0}..{y1}（用 --band 可覆盖）")
        else:
            y0, y1 = int(0.85 * H), int(0.985 * H)
            print(f"未探测到字幕带，使用默认 y={y0}..{y1}（用 --band 指定）")
    cap = open_video(a.video)
    # 全分辨率灰度做差（降采样会把小字的变化抹平），每帧只存降采样后的条带用于选最静帧
    sw = 480
    grays, mads = [], []
    prev = None
    f = n = 0
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        if f_hi is not None and f >= f_hi:
            break
        if f >= f_lo:
            s = fr[y0:y1, :]
            g = cv2.cvtColor(s, cv2.COLOR_BGR2GRAY).astype(np.int16)
            mads.append(float(np.mean(np.abs(g - prev))) if prev is not None else 0.0)
            prev = g
            grays.append(cv2.resize(g, (sw, max(4, int(round((y1 - y0) * sw / W)))),
                                    interpolation=cv2.INTER_AREA).astype(np.float32))
            n += 1
        f += 1
    cap.release()
    mads_a = np.array(mads)
    cuts = [i for i, m in enumerate(mads) if m > a.th]
    if not cuts and mads_a.max() > 0:
        print(f"提示: 没有切点；带内帧差 max={mads_a.max():.2f} p90={np.percentile(mads_a, 90):.2f}，可降低 --th")
    merged = []
    for c in cuts:
        if not merged or c - merged[-1] > a.merge:
            merged.append(c)
    bounds = [0] + merged + [n]
    meta = []
    for i, (fa, fb) in enumerate(zip(bounds[:-1], bounds[1:]), 1):
        if fb - fa < 3:
            continue
        best_f, best_v = (fa + fb) // 2, 1e18
        for fi in range(fa + 1, fb - 1):
            d = float(np.mean(np.abs(grays[fi] - grays[fi - 1])) + np.mean(np.abs(grays[fi] - grays[fi + 1])))
            if d < best_v:
                best_v, best_f = d, fi
        meta.append({"idx": i, "a_f": int(fa + f_lo), "b_f": int(fb + f_lo),
                     "t0": round((fa + f_lo) / fps, 3), "t1": round((fb + f_lo) / fps, 3),
                     "bf": int(best_f + f_lo), "bt": round((best_f + f_lo) / fps, 3)})
    cap = open_video(a.video)
    os.makedirs(os.path.join(a.out, "sub_lines"), exist_ok=True)
    items, skipped = [], 0
    for m in meta:
        fr = read_frame_at(cap, m["bf"])
        if fr is None:
            continue
        strip = fr[y0:y1, :]
        if a.min_fg > 0:
            # 带内几乎没有文字（黑底 / 纯色）：这段其实没有字幕，不出条目
            g = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY)
            fg = float(np.mean(np.abs(g.astype(np.int16) - int(np.median(g))) > 40))
            if fg < a.min_fg:
                skipped += 1
                continue
            m["fg"] = round(fg, 4)
        fn = f"line_{m['idx']:03d}_f{m['bf']:05d}.png"
        imwrite_u(os.path.join(a.out, "sub_lines", fn), strip)
        m["file"] = f"sub_lines/{fn}"
        items.append((f"#{m['idx']:03d} {fmt_t(m['t0'])}-{fmt_t(m['t1'])}", strip))
    cap.release()
    meta = [m for m in meta if "file" in m]
    for k, group in enumerate(chunk(items, a.per), 1):
        p = os.path.join(a.out, f"subs_sheet_{k:02d}.jpg")
        sz = build_grid([[it] for it in group], p, cell_w=a.w, quality=90)
        print(f"  sheet {p} {sz / 1024:.0f}KB ({len(group)} 条)")
    with open(os.path.join(a.out, "subs.json"), "w", encoding="utf-8") as fp:
        json.dump({"band": [y0, y1], "fps": fps, "th": a.th,
                   "range_s": [round(f_lo / fps, 2), round(f_hi / fps, 2) if f_hi is not None else None],
                   "mad_stats": {"p50": round(float(np.percentile(mads_a, 50)), 2),
                                 "p90": round(float(np.percentile(mads_a, 90)), 2),
                                 "max": round(float(mads_a.max()), 2)} if len(mads_a) else {},
                   "skipped_no_text": skipped, "segments": meta}, fp, ensure_ascii=False, indent=1)
    print(f"{len(meta)} subtitle segments → {os.path.join(a.out, 'subs.json')}  "
          + (f"(另有 {skipped} 段带内无文字已跳过)  " if skipped else "")
          + (f"(帧差 p50={np.percentile(mads_a, 50):.2f} p90={np.percentile(mads_a, 90):.2f} max={mads_a.max():.2f})"
             if len(mads_a) else ""))


# ----------------------------------------------------------------------------
# asr-sentences
# ----------------------------------------------------------------------------

def cmd_asr_sentences(a):
    """ASR 的段落很粗（一段可能包含好几轮对话），按句末标点切成句并给出词级起止时间，
    作为整理 segments.json 的骨架；长句可在逗号处再切。"""
    with open(a.asr_json, "r", encoding="utf-8") as fp:
        d = json.load(fp)
    segs = d.get("segments", []) if isinstance(d, dict) else d
    words = [w for s in segs for w in (s.get("words") or [])]
    if not words:
        raise SystemExit("asr.json 里没有 words（需要带词级时间戳的转写结果）")
    sents, cur = [], []
    for w in words:
        cur.append(w)
        if w.get("w") and w["w"][-1] in a.breaks:
            sents.append(cur)
            cur = []
    if cur:
        sents.append(cur)
    out = []
    for ws in sents:
        out.extend(_split_long_sentence(ws, a.max_sec))
    lines = []
    for i, ws in enumerate(out, 1):
        t0, t1 = float(ws[0]["s"]), float(ws[-1]["e"])
        lines.append(f"{i:03d} [{fmt_t(t0)} - {fmt_t(t1)}] ({t1 - t0:5.2f}s) " + "".join(w["w"] for w in ws))
    text = "\n".join(lines)
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="\n") as fp:
            fp.write(text + "\n")
        print(f"{len(out)} 句 → {a.out}")
    else:
        print(text)
    print(f"{len(out)} 句（{len(sents)} 个整句，{len(out) - len(sents)} 处按 --max-sec 再切）", file=sys.stderr)


def _split_long_sentence(ws, max_sec):
    """max_sec > 0 时，把超过该时长的句子在逗号类标点处切开（优先），否则在时间边界处切。"""
    if max_sec <= 0 or float(ws[-1]["e"]) - float(ws[0]["s"]) <= max_sec:
        return [ws]
    SOFT = ",，、;；"
    out, i = [], 0
    while i < len(ws):
        j_soft = j_any = i
        for j in range(i, len(ws)):
            if float(ws[j]["e"]) - float(ws[i]["s"]) > max_sec:
                break
            j_any = j
            if ws[j].get("w") and ws[j]["w"][-1] in SOFT:
                j_soft = j
            if ws[j].get("w") and ws[j]["w"][-1] in "。？！：；?!":
                break
        j = j_soft if j_soft > i else j_any
        if j >= len(ws) - 1:
            out.append(ws[i:])
            break
        out.append(ws[i:j + 1])
        i = j + 1
    return out


# ----------------------------------------------------------------------------
# sheet
# ----------------------------------------------------------------------------

IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")


def cmd_sheet(a):
    files = []
    for pat in a.patterns:
        if os.path.isdir(pat):
            files += [os.path.join(pat, f) for f in sorted(os.listdir(pat)) if f.lower().endswith(IMG_EXT)]
        else:
            files += sorted(glob.glob(pat))
    files = [f for f in files if f.lower().endswith(IMG_EXT) and os.path.isfile(f)]
    if not files:
        raise SystemExit("没有匹配到图片")
    items = []
    for f in files:
        im = imread_u(f)
        if im is None:
            print(f"  跳过无法读取: {f}", file=sys.stderr)
            continue
        items.append((os.path.splitext(os.path.basename(f))[0], im))
    total = 0
    for k, group in enumerate(chunk(items, a.per), 1):
        rows = [group[i:i + a.cols] for i in range(0, len(group), a.cols)]
        p = f"{a.out_prefix}_{k:02d}.jpg"
        sz = build_grid(rows, p, cell_w=a.w, quality=a.quality)
        total += 1
        print(f"  {p} {sz / 1024:.0f}KB ({len(group)} 张)")
    print(f"{len(items)} images → {total} sheets")


# ----------------------------------------------------------------------------
# ocr（可选）
# ----------------------------------------------------------------------------

def _load_ocr():
    try:
        from rapidocr import RapidOCR
        return RapidOCR()
    except ImportError:
        pass
    try:
        from rapidocr_onnxruntime import RapidOCR
        return RapidOCR()
    except ImportError:
        raise SystemExit("未安装 OCR：uv run --with rapidocr_onnxruntime scripts/video_tools.py ocr ...")


def cmd_ocr(a):
    engine = _load_ocr()
    files = [a.input] if os.path.isfile(a.input) else \
        [os.path.join(a.input, f) for f in sorted(os.listdir(a.input)) if f.lower().endswith(IMG_EXT)]
    results = {}
    for f in files:
        im = imread_u(f)
        if im is None:
            continue
        res = engine(im)
        lines = []
        items_ = res[0] if isinstance(res, tuple) and res and isinstance(res[0], list) else (res or [])
        for item in items_:
            try:
                box, text, score = item[0], item[1], item[2]
            except Exception:
                continue
            ys = [p[1] for p in box]
            xs = [p[0] for p in box]
            lines.append({"text": text, "score": round(float(score), 3), "y": float(min(ys)), "x": float(min(xs))})
        lines.sort(key=lambda d: (round(d["y"] / 15), d["x"]))
        results[f] = lines
    out = a.out or os.path.splitext(a.input)[0] + ".ocr.json"
    with open(out, "w", encoding="utf-8") as fp:
        json.dump(results, fp, ensure_ascii=False, indent=1)
    txt = os.path.splitext(out)[0] + ".txt"
    with open(txt, "w", encoding="utf-8") as fp:
        for f, lines in results.items():
            fp.write(f"## {os.path.basename(f)}\n")
            fp.write("\n".join(l["text"] for l in lines) + "\n\n")
    print(f"{len(results)} images → {out}, {txt}")
    if a.print_text:
        for f, lines in results.items():
            print(f"## {os.path.basename(f)}")
            print("\n".join(l["text"] for l in lines))


# ----------------------------------------------------------------------------
# main
# ----------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="环境自检").set_defaults(func=cmd_doctor)

    p = sub.add_parser("probe", help="视频规格")
    p.add_argument("video")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("audio", help="抽取 16kHz 单声道 wav")
    p.add_argument("video")
    p.add_argument("out")
    p.set_defaults(func=cmd_audio)

    p = sub.add_parser("events", help="两级变化检测 → timeline.json + 总览图")
    p.add_argument("video")
    p.add_argument("out")
    p.add_argument("--roi", help="幻灯片区域 x0,y0,x1,y1（像素）或 x0/y0/x1/y1（比例），排除讲师小窗/字幕带")
    p.add_argument("--title-roi", help="标题区域；给了它就以'标题区是否变化'为翻页依据（同类版式只换正文时最可靠）")
    p.add_argument("--page-th", type=float, default=0.25, help="[无标题区] 变化像素占比 ≥ 该值算翻页（默认 0.25）")
    p.add_argument("--removed-th", type=float, default=0.01, help="[无标题区] 消失的原有内容像素占比 ≥ 该值算翻页（默认 0.01）")
    p.add_argument("--scene-th", type=float, default=0.6, help="[有标题区] 变化像素占比 ≥ 该值视为整体换画面算翻页（默认 0.6）")
    p.add_argument("--title-th", type=float, default=3.0, help="[有标题区] 标题区灰度平均差 ≥ 该值算翻页（默认 3）")
    p.add_argument("--reveal-th", type=float, default=0.003, help="页内出现阈值：变化像素占比 ≥ 该值算元素出现（默认 0.003）")
    p.add_argument("--major-th", type=float, default=0.04, help="页内事件变化占比 ≥ 该值标记 major，提示可能漏判翻页（默认 0.04）")
    p.add_argument("--suspect-area", type=float, default=0.15, help="页内首末帧变化占比 ≥ 该值提示'可能含翻页'（默认 0.15）")
    p.add_argument("--tau", type=int, default=12, help="单像素判定为变化的灰度差（默认 12，噪声大可调高）")
    p.add_argument("--fg-th", type=int, default=40, help="前景判定：偏离本帧背景灰度（中位数）超过该值算文字/图形（默认 40）")
    p.add_argument("--baseline", type=float, default=0.7, help="长基线秒数，用于抓淡入淡出/打字机（默认 0.7）")
    p.add_argument("--step", type=int, default=1, help="每 N 帧采样一帧（长视频可用 2）")
    p.add_argument("--downscale", type=int, default=320, help="分析用缩放宽度（默认 320）")
    p.add_argument("--merge-gap", type=float, default=0.3, help="页内事件的合并间隔秒数（默认 0.3）")
    p.add_argument("--min-plateau", type=float, default=0.4, help="稳定段最短秒数（默认 0.4）")
    p.add_argument("--mask", choices=["auto", "on", "off"], default="auto",
                   help="循环动画遮蔽：auto=噪声底线过高时自动启用（默认）；板内有声波/闪烁灯时用 on")
    p.add_argument("--anim-freq", type=float, default=0.03, help="像素在超过该比例的帧里变化即判为循环动画（默认 0.03）")
    p.add_argument("--mask-max", type=float, default=0.9, help="遮蔽像素占比超过该值则放弃遮蔽（默认 0.9）")
    p.add_argument("--robust", choices=["auto", "on", "off"], default="auto",
                   help="鲁棒模式：比较块平均缩略图（声波/闪烁/颗粒噪声被抹平），auto=噪声高时自动启用（默认）")
    p.add_argument("--sample-s", type=float, default=0.2, help="[鲁棒] 采样间隔秒数（默认 0.2）")
    p.add_argument("--thumb-w", type=int, default=64, help="[鲁棒] 缩略图宽度（默认 64，每像素≈15×15 块均值）")
    p.add_argument("--thumb-tau", type=int, default=25, help="[鲁棒] 块均值跳变阈值（默认 25）")
    p.add_argument("--thumb-fg", type=int, default=15, help="[鲁棒] 块前景判定阈值（默认 15）")
    p.add_argument("--refine-th", type=float, default=0.05, help="[鲁棒] 翻页窗口内 0.2s 变化占比 ≥ 该值视为转场开始（默认 0.05）")
    p.add_argument("--cut-frac", type=float, default=0.15, help="[鲁棒] 逐帧定位硬切：相邻两帧跳变块占比 ≥ 该值即为切点（默认 0.15）")
    p.add_argument("--per", type=int, default=6, help="每张总览图放多少页（默认 6；板书信息密时不要再加）")
    p.add_argument("--max-kb", type=int, default=900, help="单张拼图体积上限 KB（默认 900）")
    p.add_argument("--cell-w", type=int, default=480, help="总览图单元宽度（默认 480）")
    p.add_argument("--stages", action=argparse.BooleanOptionalAction, default=True, help="同时输出每页各阶段的拼图")
    p.add_argument("--max-stages", type=int, default=12, help="阶段图每页最多展示多少个事件（默认 12，超出均匀抽样）")
    p.add_argument("--stage-cols", type=int, default=6, help="阶段图每行最多单元数（默认 6）")
    p.add_argument("--stage-rows", type=int, default=6, help="每张阶段图放多少行（默认 6）")
    p.add_argument("--stage-w", type=int, default=320, help="阶段图单元宽度（默认 320）")
    p.add_argument("--no-sheets", action="store_true", help="只写 timeline.json，不拼图")
    p.add_argument("--growth", action=argparse.BooleanOptionalAction, default=True,
                   help="按页内内容增长曲线给出阶段图候选：标题态 / 停顿点 / 25-50-75%%（默认开；打字机、逐条出现、"
                        "配图擦入都适用，不依赖版面）")
    p.add_argument("--pause", type=float, default=0.4, help="[增长曲线] 停顿多少秒算一个阶段边界（默认 0.4）")
    p.set_defaults(func=cmd_events)

    p = sub.add_parser("pick", help="按帧号/时间精确抽帧")
    p.add_argument("video")
    p.add_argument("out")
    p.add_argument("--frames", help="帧号列表，逗号分隔")
    p.add_argument("--times", help="时间（秒）列表，逗号分隔")
    p.add_argument("--names", help="输出文件名列表（不含扩展名），与帧一一对应")
    p.add_argument("--roi", help="裁剪区域 x0,y0,x1,y1 或比例 x0/y0/x1/y1")
    p.add_argument("--scale", type=float, default=1.0, help="裁剪后放大倍数（小字看不清时用 1.5~2）")
    p.add_argument("--grid", action="store_true", help="额外输出带坐标网格的整帧 JPG，便于确定 ROI")
    p.add_argument("--jpg", action="store_true",
                   help="输出 JPG 而不是无损 PNG（目视核对用；主截图仍用 PNG）。超过 --max-kb 自动降画质")
    p.add_argument("--quality", type=int, default=88, help="--jpg 的 JPEG 质量（默认 88）")
    p.add_argument("--max-kb", type=int, default=500, help="--jpg 单张体积上限 KB（默认 500）")
    p.add_argument("--burst", type=int, default=1, help="每个时刻连抽 N 帧（默认 1），挑光标熄灭/不眨眼的帧")
    p.add_argument("--interval", type=float, default=0.17, help="--burst 的抽帧间隔秒数（默认 0.17，覆盖 0.5s 闪烁周期）")
    p.add_argument("--burst-w", type=int, default=480, help="--burst 核对图单元宽度（默认 480）")
    p.add_argument("--no-sheet", action="store_true", help="--burst 时不生成核对拼图")
    p.set_defaults(func=cmd_pick)

    p = sub.add_parser("subs", help="烧录字幕带切分")
    p.add_argument("video")
    p.add_argument("out")
    p.add_argument("--band", help="字幕带 y0,y1（默认 0.85H~0.985H）")
    p.add_argument("--range", help="只分析这段时间：t0,t1（秒或 mm:ss）；文字卡片没有字幕的段落不必扫")
    p.add_argument("--th", type=float, default=8.0, help="字幕切换阈值：带内灰度平均差（默认 8）")
    p.add_argument("--merge", type=int, default=5, help="相邻切点合并帧数（默认 5）")
    p.add_argument("--min-fg", type=float, default=0.001,
                   help="字幕带内文字像素占比低于该值的条目视为'无字幕'跳过（默认 0.001；全保留用 0）")
    p.add_argument("--per", type=int, default=12, help="每张核对图放多少条（默认 12）")
    p.add_argument("--w", type=int, default=960, help="核对图宽度（默认 960）")
    p.set_defaults(func=cmd_subs)

    p = sub.add_parser("sheet", help="拼总览图")
    p.add_argument("patterns", nargs="+")
    p.add_argument("out_prefix")
    p.add_argument("--cols", type=int, default=3)
    p.add_argument("--w", type=int, default=480)
    p.add_argument("--per", type=int, default=9, help="每张拼图放多少张图（默认 9；一组图想拼成一张就设成 ≥ 图片数）")
    p.add_argument("--quality", type=int, default=88)
    p.set_defaults(func=cmd_sheet)

    p = sub.add_parser("asr-sentences", help="ASR JSON → 按标点分句，带词级起止时间（整理字幕对照的骨架）")
    p.add_argument("asr_json", help="run_asr.py 输出的 .json")
    p.add_argument("--out", help="输出 TXT 路径（默认只打印）")
    p.add_argument("--max-sec", type=float, default=0.0,
                   help="超过该秒数的长句在逗号处再切（默认 0 不切）；字幕一条别太长时用 8")
    p.add_argument("--breaks", default="。？！：；?!", help="当作句末的标点（默认 。？！：；?!）")
    p.set_defaults(func=cmd_asr_sentences)

    p = sub.add_parser("ocr", help="图片 OCR（需 rapidocr）")
    p.add_argument("input", help="图片或目录")
    p.add_argument("--out", help="输出 JSON 路径（默认 <input>.ocr.json）")
    p.add_argument("--print-text", action="store_true")
    p.set_defaults(func=cmd_ocr)

    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
