"""从 CNB 平台的模型仓库下载 faster-whisper 模型文件（国内下载模型用，支持 LFS）。

用法：
  python scripts/cnb_model_dl.py "<CNB仓库slug>" "<输出目录>" "<文件1,文件2,...>"
  例：python scripts/cnb_model_dl.py "<slug>" "%USERPROFILE%/.cache/video-ppt-notes/whisper-large-v3" \
        "model.bin,config.json,tokenizer.json,vocabulary.txt"
依赖：cnb CLI（已登录）；文件名以仓库列表为准，含 preprocessor_config.json 等一并拉齐。
下载后设置 WHISPER_MODEL=<输出目录>，run_asr.py 会优先使用它。
"""
import base64
import json
import os
import subprocess
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def run_cnb_json(args):
    r = subprocess.run(["cnb"] + args + ["-v"], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
    return json.loads(r.stdout)["data"]


def download_repo_files(slug, filenames, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    for fn in filenames:
        out_path = os.path.join(out_dir, fn)
        if os.path.exists(out_path) and os.path.getsize(out_path) > 1000:
            print(f"skip existing {out_path}", flush=True)
            continue
        data = run_cnb_json(["git", "get-content", "--repo", slug, "--file-path", fn])
        if data.get("type") == "lfs" or "lfs_oid" in data:
            oid = data["lfs_oid"]
            lurl = data.get("lfs_download_url")
            print(f"{fn}: LFS size={data.get('lfs_size')} oid={oid[:12]}...", flush=True)
            env = os.environ.copy()
            cmd = ["curl", "-L", "--fail", "--retry", "3", "-o", out_path]
            if lurl:
                cmd += ["-H", f"Authorization: Bearer {env.get('CNB_TOKEN', '')}", lurl]
            else:
                link_data = run_cnb_json(["git", "get-presigned-lfs-download-link", "--slug", slug, "--oid", oid])
                cmd += [link_data.get("url") or link_data.get("download_url")]
            subprocess.run(cmd, check=True)
        else:
            with open(out_path, "wb") as fp:
                fp.write(base64.b64decode(data["content"]))
        print(f"{fn}: saved, size={os.path.getsize(out_path)}", flush=True)


if __name__ == "__main__":
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    download_repo_files(sys.argv[1], sys.argv[3].split(","), sys.argv[2])
