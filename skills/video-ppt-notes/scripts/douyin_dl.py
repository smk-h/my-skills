# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""抖音视频下载（无水印）+ 元数据。仅用标准库：解析分享页 window._ROUTER_DATA，把 playwm 换成 play。

用法：
  python3 scripts/douyin_dl.py "<分享链接或含链接的文本>" "<输出目录>"
  uv run scripts/douyin_dl.py "<分享链接或含链接的文本>" "<输出目录>"   # 有内联元数据头，uv 不会碰当前项目的 venv
输出：<输出目录>/video.mp4、<输出目录>/meta.json
后续用 `uv run scripts/video_tools.py probe <输出目录>/video.mp4` 校验时长与规格。
依赖：curl（Windows 10+ 自带）。
"""
import json
import os
import re
import subprocess
import sys
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1")


def get_video_info(url):
    url = re.search(r"https?://\S+", url).group(0) if "http" in url else url
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    final_url = urllib.request.urlopen(req, timeout=20).geturl()
    m = re.search(r"/video/(\d+)", final_url) or re.search(r"/video/(\d+)", url)
    if not m:
        raise RuntimeError(f"无法从链接解析视频 ID: {final_url}")
    vid = m.group(1)
    share_url = f"https://www.iesdouyin.com/share/video/{vid}/"
    req = urllib.request.Request(share_url, headers={"User-Agent": UA, "Referer": "https://www.douyin.com/"})
    html = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
    m = (re.search(r"window\._ROUTER_DATA\s*=\s*(\{.*?\})</script>", html, re.S)
         or re.search(r"window\._ROUTER_DATA\s*=\s*(\{.*\})\s*</script>", html, re.S))
    if not m:
        raise RuntimeError("分享页里没有 window._ROUTER_DATA（接口可能已变，改用 uvx yt-dlp 或让用户在 App 内下载后提供本地文件）")
    data = json.loads(m.group(1))
    item = data["loaderData"]["video_(id)/page"]["videoInfoRes"]["item_list"][0]
    video = item.get("video", {})
    play_urls = [u.replace("playwm", "play") for u in video.get("play_addr", {}).get("url_list", [])]
    for br in video.get("bit_rate", []) or []:
        for u in (br.get("play_addr", {}) or {}).get("url_list", []):
            play_urls.append(u.replace("playwm", "play"))
    play_urls += list(video.get("play_addr", {}).get("url_list", []))  # 兜底：带水印
    return {
        "id": vid,
        "share_url": share_url,
        "source_url": url,
        "desc": item.get("desc", ""),
        "author": (item.get("author") or {}).get("nickname", ""),
        "duration_ms": video.get("duration", 0),
        "width": video.get("width"),
        "height": video.get("height"),
        "play_urls": list(dict.fromkeys(play_urls)),
    }


def looks_like_media(path):
    """下载失败时服务端可能返回 HTML/JSON 错误页，不能当成视频。"""
    if not os.path.isfile(path) or os.path.getsize(path) < 100_000:
        return False
    with open(path, "rb") as fp:
        head = fp.read(16).lstrip()
    return not head.startswith((b"<", b"{", b"["))


def download(urls, out_path):
    for u in urls:
        try:
            if os.path.exists(out_path):
                os.remove(out_path)
            subprocess.run(["curl", "-L", "--fail", "--max-time", "180", "-A", UA,
                            "-e", "https://www.douyin.com/", "-o", out_path, u],
                           check=True, capture_output=True)
            if looks_like_media(out_path):
                return u
        except Exception as e:
            print("failed url:", u, e, file=sys.stderr)
    raise RuntimeError("所有下载地址都失败了（可用 uvx yt-dlp 重试，或让用户在 App 内下载后提供本地文件）")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    url, out_dir = sys.argv[1], sys.argv[2]
    os.makedirs(out_dir, exist_ok=True)
    info = get_video_info(url)
    vpath = os.path.join(out_dir, "video.mp4")
    info["downloaded_from"] = download(info["play_urls"], vpath)
    info["local_file"] = "video.mp4"
    with open(os.path.join(out_dir, "meta.json"), "w", encoding="utf-8") as fp:
        json.dump(info, fp, ensure_ascii=False, indent=2)
    print(json.dumps({k: info[k] for k in ("id", "author", "desc", "duration_ms")}, ensure_ascii=False))
    print(f"saved: {vpath} ({os.path.getsize(vpath) // 1024} KB)")
