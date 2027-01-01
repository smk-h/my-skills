# 排错

## 环境

| 现象 | 处理 |
|---|---|
| `uv` 不存在 | 安装：`powershell -c "irm https://astral.sh/uv/install.ps1 \| iex"`；或改用任意装了 `opencv-python-headless numpy imageio-ffmpeg faster-whisper` 的 Python 直接跑脚本 |
| 首次 `uv run` 下载依赖很慢 / 超时 | 用镜像：`export UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple`（PowerShell：`$env:UV_DEFAULT_INDEX=...`）后重跑；uv 会缓存环境，之后秒开 |
| `uv run` 创建或同步了当前项目的 `.venv` | 脚本都带内联依赖声明，正常不会发生；若是在没声明的旧版本上跑，改用 `uv run --no-project`，纯标准库脚本（`douyin_dl` / `build_transcript` / `check_notes`）直接 `python3` |
| `opencv-python-headless` 装不上（Python 版本太老） | `uv run` 会自动找 ≥3.9 的解释器；没有就 `uv python install 3.12` |
| 模型下载慢 / 失败（HuggingFace） | `export HF_ENDPOINT=https://hf-mirror.com` 后重跑；或从 CNB 拉：`python3 scripts/cnb_model_dl.py "<slug>" "<目录>" "model.bin,config.json,tokenizer.json,vocabulary.txt"`，再 `export WHISPER_MODEL=<目录>`。模型目录放 `%USERPROFILE%\.cache\video-ppt-notes\` 之类的非仓库位置，别放进技能目录 |
| C 盘空间紧张 | 模型、uv 缓存都默认在 C 盘；把 `WHISPER_MODEL` 指到 E 盘目录，`UV_CACHE_DIR` 也可指到 E 盘 |
| `cuda devices = 0` 但有 NVIDIA 显卡 | Windows 下 ctranslate2 需要 cuDNN / cuBLAS DLL，默认不带；脚本会自动退回 CPU int8，可用即可，追求速度再装 CUDA 版 |
| `cnb` CLI 未登录 | `cnb` 相关登录流程见 cnb-api 技能；只影响从 CNB 拉模型这一条路 |
| 中文路径报错 | 脚本已处理（imencode 写图、短路径 / Junction 打开视频）；仍失败把输出目录改英文 |
| Linux 下 `python` 不存在 | 用 `python3` |

## 下载

| 现象 | 处理 |
|---|---|
| 抖音：`No _ROUTER_DATA` / 所有地址失败 | 分享页接口变了。改 `uvx yt-dlp "<链接>"`；再不行请用户在 App 内"保存本地"后给文件路径 |
| 抖音：下载的 `video.mp4` 很小 / probe 打不开 | 服务端返回了错误页。删掉重试一次，仍失败走上面两条 |
| yt-dlp：需要登录 / 412 | B 站等需要 Cookie 时让用户提供本地文件，不要去猜 Cookie |
| `probe` 时长与平台标称差很多 | 可能只下载了片段；对比 `meta.json` 的 `duration_ms`，不一致就重下 |

## 分页

| 现象 | 处理 |
|---|---|
| 页数明显比肉眼看到的少 / 多 | 看 `top_changes` 里变化最大的帧是否就是肉眼看到的翻页；按 `frame-selection.md` 的调优表调一个参数重跑 |
| `events` 提示"噪声底线已不低于 reveal_th" | 先 `--roi` 排除运动区域，再 `--tau` / `--reveal-th` |
| 淡入淡出转场完全没检出 | `--baseline` 默认 0.7s，转场更长（1s+）时改 `--baseline 1.2` |
| 抽出的帧和 `timeline` 时间对不上 | 变帧率视频（VFR）。`probe` 看 `frames` 与 `duration×fps` 是否一致；不一致就改用 `--times`（脚本按 fps 换算仍可能有偏差）并以画面为准 |
| 页内一直有小事件、稳定段为零 | 鼠标 / 光标 / 循环动画；`--reveal-th 0.01`，或接受 `[无稳定段]` 后用 `--times` 手动指定 |
| 输出提示"以下时间段没有生成片段" | 那段画面持续运动（滚动文档、视频），被归入转场，属正常；`pick` 确认内容，非 PPT 放 `其他画面参考/` |
| overview 里页面底部像被切掉 | 单元格按 `--roi` 裁剪的缩略图，看不到 ROI 外的内容；`pick --jpg` 抽全幅核对 |
| 打字机卡片找不到段落边界的时刻 | 看 stages 图的 ST 候选（标题态 / 最长停顿 / 25-50-75%），挑"一段刚打完"的；不够就用 `--pause` 调停顿门槛或按 `plateaus` 手动 `pick` |
| 同一标题出现两页 | 可能是同一关的上下两张卡（整幅清空重打），看 overview 末帧 / 首帧：内容整个换掉就是两页，照常编号并在页标题里注明"上 / 下" |

## 字幕

| 现象 | 处理 |
|---|---|
| PPT 段没有烧录字幕，`subs` 出一堆黑条 | 文字卡片类视频的常态。`subs --range t0,t1` 只扫有字幕的片段；带内无文字的段会自动跳过。PPT 段改用卡片文字校对（`pick --scale 1.5 --jpg` 放大读） |
| `subs` 条数远少于肉眼所见 | 字幕带探测偏了（`auto band` 范围不含字幕文字），用 `pick --grid` 量出 `y0,y1` 后 `--band` 指定；或 `--th 4` |
| `subs` 条数远多于字幕数 | 背景在动（字幕叠在滚动画面上）：`--th 12`，或 `--band` 收窄到只含文字；读的时候把同一条的碎片合并 |
| 字幕和 ASR 对不上时间 | 烧录字幕通常比语音提前 / 滞后 0.1–0.3s，正常；以字幕切换时间为骨架 |
| 视频没有烧录字幕 | 跳过 `subs`；有卡片文字就用卡片校对，否则直接用 `asr-sentences` 的句子整理 segments；"说明"里写清依据 |
| ASR 段落太粗，一段含好几轮对话 | `video_tools.py asr-sentences asr.json [--max-sec 8]` 按句末标点分句并给出词级时间 |
| ASR 同音错字多（块级 / 快极、索引 / 锁引） | 看画面上有没有标准写法：卡片文字、烧录字幕、标题都算；放大读图逐条改，别靠猜 |
| 多人对话分不清谁说的 | 看画面：情景剧通常有角色字幕颜色 / 名字标签；没有就按语境推断并在说明里注明"角色为推断" |

## 写文档

| 现象 | 处理 |
|---|---|
| `check_notes.py` 报"口播遗漏" | 字幕对照里这条没出现在内容总结对应页的引用块里。把口播放进该页 `>` 引用块；标 `P00` 的条目要在第三节的引用块里；页面引用块里的括注、斜杠不影响匹配（校验会去掉标点比对） |
| 报"有主图但文档缺对应页标题" | 每页都要有 `### Pxx` 标题（或 `<a id="pxx">`），速查表也用同样编号 |
| 报"主图编号不连续" | 中间页可能被合并或漏抽；对照 `timeline.json` 补齐或重编号 |
| 报"图片链接不存在" | 路径大小写 / 中文文件名；链接用相对路径 `slides/P01.png`，不要写绝对路径 |
| 图片发给视觉模型报 413 / 太大 | 核对图用 `pick --jpg`（单张 ≤500KB）或 `sheet` 拼图；不要一次发多张 PNG |
| 卡片末尾被画面底边截断 | 源视频本身如此时，画面转述写到可见处，用〔〕标注"画面截断，口播续：…"，缺的字按 ASR 补 |
| 口播和画面主题对不上（画面已切到总结卡、口播还在念上一段） | 如实分别转述双方并在小结注明，不要为了对齐改写任何一方 |
