---
name: vitepress-cnb-docs
description: 初始化 VitePress 文档站点并接入 @docs-site/vitepress-theme-cnb 主题：创建 docs/ 工程与 sdoc 文档目录、安装最新版主题并配置主题入口与 cnbThemePlugin、生成 CNB 每日检查并自动更新主题版本的定时流水线。用于"初始化 vitepress 文档"、"新建文档站"、"接入 CNB 主题"、"创建 sdoc 目录"、"生成 CNB 定时更新流水线"等场景。
---

# 初始化 VitePress + CNB 主题文档站

在目标仓库中完成：VitePress 初始化（最新稳定版）→ 创建 `sdoc` 文档目录 → 安装最新版 `@docs-site/vitepress-theme-cnb` 主题并接入 → 生成 CNB 定时检查并自动更新主题的流水线。`assets/` 下提供可直接复制的模板文件。

## 何时触发

- "帮我初始化一下 vitepress 文档库"、"新建一个文档站"
- "在 docs/sdoc 下放文档"、"创建 sdoc 目录"
- "安装 / 接入 / 升级 @docs-site/vitepress-theme-cnb"
- "生成 CNB 定时检查主题更新并自动提交的流水线"

## 流程

### 1. 前置检查与参数确认

1. 确认文档根目录：默认 `<仓库根>/docs/`，用户指定时从其指定（下文以 `docs/` 为例）。
2. 查询最新稳定版本，**不要使用 `next` / alpha 标签**：
   ```bash
   npm view vitepress version            # 取 latest 稳定版（不要 next/alpha）
   npm view @docs-site/vitepress-theme-cnb version peerDependencies
   ```
   注意 VitePress 的 `dist-tags` 中 `next` 可能是 `2.0.0-alpha.x` 之类的预览版，一律优先 `latest`。
3. 确认 Node 版本满足 VitePress 要求（Node 18+，通常本机为 24.x）；无 `npm` 时先提示用户。
4. 检查仓库是否已有 `.cnb.yml`、`.cnb/workflows/`、已有文档与忽略规则，避免覆盖。

### 2. VitePress 初始化

交互式 `npm create vitepress@latest` 不支持非交互参数，直接按模板创建文件。**模板不写死任何 npm 包版本**，统一通过 `@latest` 安装，由 npm 将实际解析到的最新稳定版写入 `package.json` 与 `package-lock.json`，避免新站点沿用模板创建时的旧版本。

1. 创建目录 `docs/` 与文档源目录 `docs/sdoc/`。
2. 复制 `assets/docs/package.json` 到 `docs/package.json`（仅有 `docs:dev`、`docs:build`、`docs:preview` 脚本，无 `devDependencies`）。
3. 复制 `assets/.vitepress/config.mts` 到 `docs/.vitepress/config.mts`，替换 `__SITE_TITLE__`、`__SITE_DESCRIPTION__`，按需要调整 `nav`、`sidebar`；保留 `srcDir: 'sdoc'`（文档全部放在 `sdoc` 下，URL 仍为 `/`、`/xxx`）。
4. 复制 `assets/sdoc/index.md` 到 `docs/sdoc/index.md` 并替换占位符；可按需补充 `markdown-examples.md`、`api-examples.md` 等页面。
5. 复制 `assets/docs.gitignore` 到 `docs/.gitignore`（忽略 `node_modules`、`.vitepress/dist`、`.vitepress/cache`），不要把构建产物写入根 `.gitignore`。
6. 安装最新稳定版 VitePress 与 Vue（由 npm 写入实际版本号），并构建验证：
   ```bash
   npm install --prefix docs -D vitepress@latest vue@latest
   npm run --prefix docs docs:build
   ```
   Windows 下用 Git Bash 时用 `npm install --prefix docs`，不要 `cd` 进目录再执行以保持与技能约定一致。

### 3. 接入 @docs-site/vitepress-theme-cnb 主题

1. 安装最新版主题（`@latest` 会同时写入 `docs/package.json` 与 `package-lock.json`）：
   ```bash
   npm install --prefix docs -D @docs-site/vitepress-theme-cnb@latest
   ```
   安装后用 `npm view @docs-site/vitepress-theme-cnb version` 与已安装版本核对，确认拿到的是 `latest` 而非 `next` 预览版。
2. 创建主题入口 `docs/.vitepress/theme/index.ts`（复制 `assets/.vitepress/theme/index.ts`）：
   ```ts
   import Theme from '@docs-site/vitepress-theme-cnb'
   import '@docs-site/vitepress-theme-cnb/style.css'

   export default Theme
   ```
   VitePress 通过该文件加载客户端主题，`config.mts` 没有 `theme` 选项，不能在 config 中直接引入主题。
3. 按已安装的主题版本修改 `docs/.vitepress/config.mts`：
   - **`>= 0.2.0`**（推荐）：在文件顶部增加 `import { cnbThemePlugin } from '@docs-site/vitepress-theme-cnb/plugin'`，并在 `defineConfig({...})` 中加入：
     ```ts
     vite: {
       plugins: [cnbThemePlugin()]
     },
     ```
     插件自动处理 SSR `noExternal`、CNB 环境监听 `0.0.0.0` + `allowedHosts: ['.cnb.run']` 以及预览地址输出，**不要再手写** `vite.ssr.noExternal`。
   - **`< 0.2.0`**：不引入插件，改为在 `config.mts` 中手写 `vite: { ssr: { noExternal: ['@docs-site/vitepress-theme-cnb'] } }`。
4. 验证构建，并确认主题已打包：
   ```bash
   npm run --prefix docs docs:build
   grep -rl "vitepress-theme-cnb\|fireworks\|heroTintPlate" docs/.vitepress/dist/assets
   ```
5. 主题可选配置通过 `themeConfig.cnb` 设置（面包屑、侧边栏折叠、回到顶部、烟花、Hero 动态背景等），未配置使用默认值；面包屑需在 `breadcrumb.categories` 中按首级目录配置才会显示。

### 4. 生成 CNB 定时更新流水线

目标：每天检查 `@docs-site/vitepress-theme-cnb` 是否有新版本，有则更新依赖、验证构建并自动提交推送；无更新不提交。

1. 复制 `assets/cnb-crontab.yml` 到 `.cnb/workflows/cnb-crontab.yml`（默认 `main` 分支，`'crontab: 0 1 * * *'` 每天 01:00 Asia/Shanghai；可按用户要求调整 cron）。
2. 在根 `.cnb.yml` 的 `include` 中启用该文件（已有 `include` 时按 2 空格缩进追加一行 `- .cnb/workflows/cnb-crontab.yml`；若是注释行需取消注释并保留缩进）。没有 `.cnb.yml` 时创建：
   ```yaml
   include:
     - .cnb/workflows/cnb-crontab.yml
   ```
3. 流水线结构（模板已实现）：
   - stage 1：读取 `docs/package.json` 中当前版本与 `npm view @docs-site/vitepress-theme-cnb version` 比较，用 `echo "##[set-output key=value]"` + `exports` 输出 `HAS_UPDATE`、`LATEST_VERSION`；
   - stage 2（`if: [ "$HAS_UPDATE" = "true" ]`）：`npm install --prefix docs -D @docs-site/vitepress-theme-cnb@$LATEST_VERSION` 后 `npm run --prefix docs docs:build`；
   - stage 3（同上条件）：用内置 `CNB_TOKEN` / `CNB_TOKEN_USER_NAME` / `CNB_WEB_HOST` / `CNB_REPO_SLUG` 配置 git 认证，仅 `git add docs/package.json docs/package-lock.json`，`git diff --cached --quiet` 兜底跳过无变化提交，提交信息为 `ci(cnb): 更新 @docs-site/vitepress-theme-cnb 至 <版本>`，推送到 `$CNB_BRANCH`。
4. 校验 YAML 语法（本机没有 PyYAML 时可用临时环境）：
   ```bash
   uv run --no-project --with pyyaml python -c "import yaml,sys; [yaml.safe_load(open(f, encoding='utf-8')) for f in sys.argv[1:]]; print('YAML OK')" .cnb.yml .cnb/workflows/cnb-crontab.yml
   ```
5. 收尾检查 `git status --short`，仅包含预期文件；**不要自动 `git commit`**（遵循 git-commit-spec，先展示提交信息并等待用户确认）。

## 避坑清单

- **不要写死版本**：`assets/` 下所有模板都不含固定 npm 版本号，创建站点时统一用 `npm install --prefix docs -D <pkg>@latest` 安装，让 npm 把实际最新稳定版写入 `docs/package.json` / `docs/package-lock.json`；不要在模板或命令里复制旧会话用过的版本号。
- **Node 镜像**：`assets/cnb-crontab.yml` 中的 `docker.image: node:24` 为当前 Node LTS 主版本，新站点生成时按需核对是否换成当时的最新 LTS 主版本（只影响 CI 运行环境，不影响依赖版本）。
- **主题版本写法**：`0.2+` 必用 `cnbThemePlugin()`；若不小心写到旧写法，构建仍能过，但会丢失 CNB 预览环境适配（监听地址、`.cnb.run` 域名、访问地址输出）。
- **主题入口不可省**：`.vitepress/theme/index.ts` 负责导出主题与样式，配置文件中没有加载主题对象的入口。
- **crontab 同步**：定时任务配置通过 `.cnb.yml` 的 `include` 引入；推送包含 `.cnb.yml` 变更到目标分支后系统才会同步解析 crontab；crontab 键必须为明确分支名（如 `main`），不支持 glob。
- **执行身份与权限**：定时任务的 `CNB_TOKEN` 以最后修改该 crontab 配置并推送的用户身份签发，仅具备当前仓库读写权限；若 `main` 是保护分支且禁止直接 push，自动提交会被拒绝，需要单独授权或改用 PAT。
- **变量传递**：stage 间传值必须 `##[set-output key=value]` 与 `exports: { key: ENV }` 成对出现，仅 `set-output` 不会让后续 stage 读到。
- **无更新不提交**：检查阶段版本一致时输出 `has_update=false` 并正常退出，后两个 stage 由 `if` 条件跳过；提交阶段再以 `git diff --cached --quiet` 兜底。
- **路径与缩进**：`.cnb.yml` 的 `include` 列表项必须保持 2 空格缩进；`sdoc` 通过 `srcDir` 接入，不要移动 `.vitepress/` 与 `package.json`。
- **安全**：不要提交真实令牌或 `.env`；仓库根与 `docs/` 的忽略规则分开维护。
- **Windows**：在 Git Bash 下执行时 `uv` 可能不在 PATH（常见位置 `~/.local/bin/uv`），`npm install --prefix docs` 可避免 `cd` 带来的路径问题。

## 附带资源

- `assets/docs/package.json`：脚本模板（不含固定依赖版本，依赖由 `npm install ...@latest` 写入）
- `assets/docs.gitignore`：`docs/` 局部忽略规则
- `assets/.vitepress/config.mts`：站点配置模板（`srcDir: 'sdoc'`，第 3 步按主题版本追加 `cnbThemePlugin()`）
- `assets/.vitepress/theme/index.ts`：主题入口模板
- `assets/sdoc/index.md`：首页模板
- `assets/cnb-crontab.yml`：CNB 定时检查并更新主题的流水线模板
