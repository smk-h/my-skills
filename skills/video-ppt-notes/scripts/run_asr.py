# /// script
# requires-python = ">=3.9"
# dependencies = [
#   "faster-whisper>=1.1",
#   "numpy>=1.23",
#   "imageio-ffmpeg>=0.4.9",
# ]
# ///
"""faster-whisper 转写：视频 / 音频 → JSON（段落 + 词级时间戳）+ SRT + TXT。

用法：
  uv run scripts/run_asr.py <媒体文件> --out <输出前缀> [--model large-v3|本地目录] [--lang zh] [--prompt "术语提示"]
  uv run scripts/run_asr.py --check                 # 只检查环境与模型，不转写

输出：<out>.json / <out>.srt / <out>.txt
环境变量：
  WHISPER_MODEL  本地模型目录（存在时优先于 --model 名称）
  HF_ENDPOINT    国内下载模型前设为 https://hf-mirror.com
  ASR_THREADS    CPU 线程数（默认 8）
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import wave

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# hf-mirror 等镜像不支持 Xet(CAS) 协议，强制走普通 HTTP 下载；关掉符号链接警告（Windows 非开发者模式）
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

DEFAULT_PROMPT = "以下是普通话的讲解、课程或分享内容，包含口语表达和专业术语。"
DEFAULT_MODEL = "large-v3"
HF_REPO = "Systran/faster-whisper-{name}"


def ffmpeg_exe():
    p = shutil.which("ffmpeg")
    if p:
        return p
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def extract_audio(media, wav_path):
    """16kHz 单声道 16bit wav（wave 模块可直接读，不依赖 soundfile/PyAV）。"""
    cmd = [ffmpeg_exe(), "-y", "-v", "error", "-i", media, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav_path]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or not os.path.isfile(wav_path) or os.path.getsize(wav_path) < 1000:
        if "does not contain any stream" in (r.stderr or ""):
            raise SystemExit("该视频没有音轨，无法转写")
        raise SystemExit(f"抽取音频失败:\n{r.stderr[-2000:]}")


def read_wav(path):
    import numpy as np
    with wave.open(path, "rb") as wf:
        assert wf.getnchannels() == 1 and wf.getsampwidth() == 2, "需要单声道 16bit wav"
        sr = wf.getframerate()
        data = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    return data.astype(np.float32) / 32768.0, sr


def resolve_model(name):
    env_dir = os.environ.get("WHISPER_MODEL")
    if env_dir and os.path.isdir(env_dir):
        return env_dir, "env WHISPER_MODEL"
    if os.path.isdir(name):
        return name, "本地目录"
    return name, "名称（首次运行自动下载）"


def ensure_model(name):
    """名称 → 先显式下载到本地缓存（失败时给出清晰提示），返回本地路径；目录则原样返回。"""
    if os.path.isdir(name):
        return name
    from huggingface_hub import snapshot_download
    try:
        return snapshot_download(HF_REPO.format(name=name))
    except Exception as e:
        raise SystemExit(
            f"模型 {name} 下载失败: {type(e).__name__}: {str(e)[:300]}\n"
            f"  HF_ENDPOINT={os.environ.get('HF_ENDPOINT') or '(默认 huggingface.co)'}\n"
            "  处理：1) 国内设 HF_ENDPOINT=https://hf-mirror.com（镜像限流时换个时间段）；\n"
            "        2) 用 scripts/cnb_model_dl.py 从 CNB 拉模型目录，再设 WHISPER_MODEL=<目录>；\n"
            "        3) 换小模型 --model medium / small 先出稿。")


def pick_device(device, compute):
    """auto：有 CUDA 就用 CUDA，否则 CPU。返回 (device, compute_type)。"""
    try:
        import ctranslate2
        n = ctranslate2.get_cuda_device_count()
    except Exception:
        n = 0
    if device == "auto":
        device = "cuda" if n > 0 else "cpu"
    if compute == "auto":
        compute = "int8_float16" if device == "cuda" else "int8"
    return device, compute


def is_cuda_error(e):
    s = str(e).lower()
    return any(k in s for k in ("cuda", "cudnn", "cublas", "gpu", "driver"))


def add_nvidia_dll_dirs():
    """Windows 下 ctranslate2 自带 cuDNN 但不带 cuBLAS；若装了 pip 版 nvidia-cublas-cu12 / nvidia-cudnn-cu12，
    把它们的 bin 目录加入 DLL 搜索路径。返回加入的目录列表。
    用法：uv run --with nvidia-cublas-cu12 scripts/run_asr.py ..."""
    import glob
    import site
    added = []
    if os.name != "nt":
        return added
    for sp in site.getsitepackages() + [site.getusersitepackages()]:
        for d in glob.glob(os.path.join(sp, "nvidia", "*", "bin")):
            if os.path.isdir(d) and any(f.lower().startswith(("cublas", "cudnn")) for f in os.listdir(d)):
                try:
                    os.add_dll_directory(d)
                    os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
                    added.append(d)
                except OSError:
                    pass
    return added


def load_model(path, device, compute, threads):
    import faster_whisper
    return faster_whisper.WhisperModel(path, device=device, compute_type=compute, cpu_threads=threads)


def warmup(model, audio, lang, prompt):
    """用开头 2 秒做一次极小推理：CUDA / cuBLAS 问题在这里暴露，而不是跑到一半才失败。"""
    list(model.transcribe(audio[:32000], language=None if lang == "auto" else lang, beam_size=1,
                          vad_filter=False, initial_prompt=prompt or None, condition_on_previous_text=False))


def srt_time(sec):
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def plain_time(sec):
    m, s = divmod(float(sec), 60)
    return f"{int(m):02d}:{s:05.2f}"


def do_check(args):
    import platform
    print(f"python {platform.python_version()}")
    try:
        import faster_whisper
        print(f"faster-whisper {faster_whisper.__version__}")
    except Exception as e:
        print(f"faster-whisper 缺失: {e}")
        return 1
    try:
        import ctranslate2
        print(f"ctranslate2 {ctranslate2.__version__}, cuda devices = {ctranslate2.get_cuda_device_count()}")
    except Exception as e:
        print(f"ctranslate2 异常: {e}")
    model, kind = resolve_model(args.model)
    print(f"model: {model}  [{kind}]")
    if os.path.isdir(model):
        size = sum(os.path.getsize(os.path.join(model, f)) for f in os.listdir(model) if os.path.isfile(os.path.join(model, f)))
        print(f"  本地模型大小 {size / 1048576:.0f} MB，文件: {sorted(os.listdir(model))[:8]}")
    else:
        print(f"  将从 HuggingFace 下载（HF_ENDPOINT={os.environ.get('HF_ENDPOINT') or '默认，国内建议 https://hf-mirror.com'}）")
    dev, comp = pick_device(args.device, args.compute)
    print(f"device: {dev}  compute_type: {comp}")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("media", nargs="?", help="视频或音频文件")
    ap.add_argument("--out", help="输出前缀（默认 <媒体所在目录>/_work/asr）")
    ap.add_argument("--model", default=DEFAULT_MODEL, help="模型名称（large-v3/medium/small…）或本地模型目录")
    ap.add_argument("--lang", default="zh", help="语言（默认 zh；多语种用 auto）")
    ap.add_argument("--prompt", default=DEFAULT_PROMPT, help="initial_prompt：写入视频主题、作者名、专业术语，显著改善同音错字")
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    ap.add_argument("--compute", default="auto", choices=["auto", "int8", "float16", "int8_float16"])
    ap.add_argument("--beam", type=int, default=3, help="beam_size（默认 3；追求质量可用 5）")
    ap.add_argument("--threads", type=int, default=int(os.environ.get("ASR_THREADS", "8")))
    ap.add_argument("--check", action="store_true", help="只检查环境")
    a = ap.parse_args()
    if a.check:
        sys.exit(do_check(a))
    if not a.media:
        raise SystemExit("请指定媒体文件，或用 --check")
    if not os.path.isfile(a.media):
        raise SystemExit(f"文件不存在: {a.media}")

    import faster_whisper
    for d in add_nvidia_dll_dirs():
        print(f"nvidia dll dir: {d}")
    model_path = ensure_model(resolve_model(a.model)[0])
    device, compute = pick_device(a.device, a.compute)
    out = a.out or os.path.join(os.path.dirname(os.path.abspath(a.media)), "_work", "asr")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)

    tmpdir = tempfile.mkdtemp(prefix="vpn_asr_")
    wav_path = os.path.join(tmpdir, "audio.wav")
    extract_audio(a.media, wav_path)
    audio, sr = read_wav(wav_path)
    print(f"audio: {len(audio) / sr:.1f}s @ {sr}Hz  model: {model_path}  device: {device} ({compute})", flush=True)

    t0 = time.time()
    try:
        model = load_model(model_path, device, compute, a.threads)
        if device == "cuda":
            warmup(model, audio, a.lang, a.prompt)
    except Exception as e:
        if device == "cuda" and is_cuda_error(e):   # CUDA / cuBLAS / cuDNN 不可用时退回 CPU
            print(f"CUDA 不可用（{str(e)[:200]}），改用 CPU int8", flush=True)
            device, compute = "cpu", "int8"
            model = load_model(model_path, "cpu", "int8", a.threads)
        else:
            shutil.rmtree(tmpdir, ignore_errors=True)
            raise SystemExit(f"模型加载失败（{type(e).__name__}: {str(e)[:300]}）。"
                             f"若提示缺 cuDNN/cuBLAS，请加 --device cpu 用 CPU 运行。")
    print(f"model loaded in {time.time() - t0:.1f}s", flush=True)

    t1 = time.time()
    segments, info = model.transcribe(
        audio,
        language=None if a.lang == "auto" else a.lang,
        beam_size=a.beam,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400},
        initial_prompt=a.prompt or None,
        condition_on_previous_text=True,
    )
    segs = []
    for s in segments:
        words = [{"w": w.word, "s": round(w.start, 3), "e": round(w.end, 3)} for w in (s.words or [])]
        segs.append({"id": s.id, "start": round(s.start, 3), "end": round(s.end, 3), "text": s.text.strip(), "words": words})
        if len(segs) <= 8 or len(segs) % 20 == 0:
            print(f"[{plain_time(s.start)}-{plain_time(s.end)}] {s.text.strip()}", flush=True)
    shutil.rmtree(tmpdir, ignore_errors=True)

    with open(out + ".json", "w", encoding="utf-8") as fp:
        json.dump({"media": os.path.abspath(a.media), "model": model_path, "language": info.language,
                   "language_probability": round(info.language_probability, 3), "duration": round(len(audio) / sr, 3),
                   "segments": segs}, fp, ensure_ascii=False, indent=1)
    # SRT 用带 BOM 的 UTF-8：Windows 下部分播放器对无 BOM 的中文 SRT 会按 GBK 解码成乱码
    with open(out + ".srt", "w", encoding="utf-8-sig", newline="\r\n") as fp:
        for i, s in enumerate(segs, 1):
            fp.write(f"{i}\n{srt_time(s['start'])} --> {srt_time(s['end'])}\n{s['text']}\n\n")
    with open(out + ".txt", "w", encoding="utf-8") as fp:
        for s in segs:
            fp.write(f"[{plain_time(s['start'])} - {plain_time(s['end'])}] {s['text']}\n")
    print(f"DONE {len(segs)} segments in {time.time() - t1:.1f}s → {out}.json / .srt / .txt", flush=True)


if __name__ == "__main__":
    main()
