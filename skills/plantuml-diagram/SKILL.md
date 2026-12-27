---
name: plantuml-diagram
description: 用 PlantUML 绘制架构图、时序图、流程图并转 SVG 嵌入 Markdown 文档。固化在线渲染的中文/皮肤/布局限制与避坑方案（空菱形、中文换行、分支收束、participant 撑宽、theme 冲突等），并固化协程/多线程/事件循环时序图的"运行 vs 挂起"彩色激活条画法。自带 render-puml.mjs 脚本把 .puml 渲染成 SVG。用于"画架构图"、"画时序图"、"plantuml"、"puml 转 svg"、"流程图"、"画图"、"多线程/协程执行时序"等场景。
---

# Skill: PlantUML 画图与 SVG 渲染

用 PlantUML 绘制技术文档配图（架构图、时序图、流程图等），用自带脚本 `scripts/render-puml.mjs`（调用 PlantUML 在线服务）把 `.puml` 渲染成 SVG，嵌入 Markdown 文档。本 skill 固化了在线渲染下的一系列限制与避坑方案，可直接套用。

## 何时触发

当用户提出以下请求时激活：

- "帮我画一张架构图/时序图/流程图"
- "把这个 ASCII 图转成 plantuml/svg"
- "puml 转 svg"、"plantuml 渲染"
- "文档里加几张图"、"给文档配图"
- 直接提到 "plantuml"、"puml"、"uml"

## 工作流程

### 第 1 步：确定目录约定

遵循"一篇文档 + 同级同名资源目录"的约定（与 markdowncli 配合）。**md 文档在哪里，同名资源目录就在同级**，不限定是 `docs/`，只要 md 与资源目录是同级兄弟关系即可：

```
<任意目录>/某主题.md               ← 文档正文（引用 ./某主题/img/xxx.svg）
<任意目录>/某主题/                 ← 同名资源目录（与 md 同级、同名去掉 .md）
  ├── layered-architecture.puml   ← 源文件（必须保留, 便于改图重渲染）
  ├── session-handshake.puml
  └── img/                        ← SVG 输出目录(脚本默认写这里)
      ├── layered-architecture.svg
      └── session-handshake.svg
```

实例（不同项目里位置不同，但结构一致）：

```
docs/MCP无状态架构演进.md          docs/MCP无状态架构演进/{*.puml, img/*.svg}
docs/串口ZMODEM文件传输设计.md     docs/串口ZMODEM文件传输设计/{*.puml, img/*.svg}
README.md                          README/{*.puml, img/*.svg}     ← 根目录文档也适用
```

- md 文档与资源目录是**同级兄弟**，目录名 = md 文件名去掉 `.md`
- `.puml` 与 `img/*.svg` **同名**，便于对照
- 文档中用相对路径引用：`![标题](./某主题/img/xxx.svg)`（`./` 指向同级同名目录）

### 第 2 步：写 .puml 源文件

按下文的**统一皮肤**和**图类型模板**编写。每个 `.puml` 必须以 `@startuml` 开头、`@enduml` 结尾。

两个语法要点（模板里已体现，写图时遵守）：

- **中文标签手动 `\n` 换行**：在线渲染对中文不做自动换行，长标签会撑破方框（组件图/活动图等有边框的节点适用；时序图消息无边框，换行策略见第 4 节）。例：`rectangle "createReadStream\n分块 8KiB" as f2`
- **`together{}` 内先定义节点再写箭头**：箭头夹在节点定义之间会 HTTP 400，应把所有节点定义放前、箭头统一放后

### 第 3 步：渲染成 SVG

```bash
# 渲染某 md 文档对应的同名资源目录下的所有 puml
node scripts/render-puml.mjs 某主题/*.puml

# 指定输出目录（默认: 各 puml 同级的 img/，即 <资源目录>/img/）
node scripts/render-puml.mjs 某主题/foo.puml --out-dir ./out-img

# 禁用 @inject:divider 后处理
node scripts/render-puml.mjs 某主题/foo.puml --no-dividers
```

脚本位置：本 skill 的 `scripts/render-puml.mjs`。它是零依赖的 ESM 脚本（仅用 Node 内置模块），复制到任意项目即可用。输出每个 SVG 时打印 `✓ xxx.puml → img/xxx.svg (NNN bytes)`，失败打印 `✗`。

### 第 4 步：嵌入文档

把渲染出的 SVG 用相对路径嵌入 Markdown：

```markdown
![三层分层架构](./某主题/img/layered-architecture.svg)
```

## 统一皮肤（强制套用，保证视觉一致）

每张图开头都加这套 skinparam（基于 `!theme plain` + 白底 + Segoe UI + 蓝色系）。时序图、组件图、活动图各自的皮肤片段见下文模板。

通用配色语义：

| 颜色 | 用途 |
|---|---|
| `#FFFFFF` | 背景底色 |
| `#7A93BE` | 边框主色（矩形/参与者/生命线/分组框） |
| `#DCE9FB` | 浅蓝底——主参与者/容器（如 MCP、本地侧） |
| `#DDF3E4` | 浅绿底——中间层（如串口、传输层） |
| `#FFF3D6` | 浅黄底——第三方库/外部设备（如 zmodem.js、设备端） |
| `#F7F9FC` | 极浅蓝底——普通处理节点（rectangle/activity 矩形） |
| `#FFFBE6` / `#E0B400` / `#5C4A00` | 黄色便签（note）的底/边/字 |
| `#5A5A5A` / `#333333` | 箭头线/箭头标签字 |
| `#BF4520` | 激活条——任务**运行中**（占用线程/CPU，正在执行） |
| `#B0B0B0`（激活条） | 激活条——任务**挂起/休眠**（不占线程，等待 IO 或定时器）；灰色竖条，与红色运行条、浅蓝参与者底色区分 |

## 图类型模板

### 1. 时序图（sequence）——最稳定，优先用于"交互/往返/角色通信"

```plantuml
@startuml 标题
!theme plain
skinparam backgroundColor #FFFFFF
skinparam shadowing false
skinparam defaultFontName "Segoe UI"
skinparam ArrowColor #5A5A5A
skinparam ArrowFontColor #333333
skinparam ArrowFontSize 12
skinparam SequenceParticipantBorderColor #7A93BE
skinparam SequenceParticipantBackgroundColor #DCE9FB
skinparam SequenceParticipantFontColor #1F2933
skinparam SequenceLifeLineBorderColor #7A93BE
skinparam SequenceGroupBackgroundColor #F7F9FC
skinparam SequenceGroupBorderColor #7A93BE
skinparam NoteBackgroundColor #FFFBE6
skinparam NoteBorderColor #E0B400
skinparam NoteFontColor #5C4A00

title <一句话标题>

participant "MCP\n(本地)" as M
participant "串口\n(传输层)" as S
participant "设备\n(rz/sz)" as D

== 阶段一：建立会话 ==

M -> S  : 消息（实线 = 请求）
S --> M : 消息（虚线 = 响应）
M -> M  : 自调用（本地处理）

note over M, D
  跨多参与者的说明用 note over
end note

@enduml
```

### 2. 组件/结构图（component/rectangle）——用于"分层/拓扑"

```plantuml
@startuml 标题
!theme plain
skinparam backgroundColor #FFFFFF
skinparam shadowing false
skinparam roundCorner 10
skinparam defaultFontName "Segoe UI"
skinparam ArrowColor #5A5A5A
skinparam ArrowFontColor #333333
skinparam ArrowFontSize 11
skinparam rectangle {
  BackgroundColor #F7F9FC
  BorderColor #7A93BE
  BorderThickness 1
  FontColor #1F2933
  FontSize 12
}
skinparam note {
  BackgroundColor #FFFBE6
  BorderColor #E0B400
  FontColor #5C4A00
  FontSize 10
}

title <一句话标题>

rectangle "工具层\nsrc/.../transfer.ts" as tool #DCE9FB {
  rectangle "serial_upload" as up #FFFFFF
}
rectangle "协议桥接层" as bridge #DDF3E4
rectangle "传输层" as transport #FFE8E8

tool -down-> bridge : 调用 zmodemSend
bridge -down-> transport : rawWrite()

@enduml
```

### 3. 活动图（activity beta）——用于"流程/分支/循环"

```plantuml
@startuml 标题
!theme plain
skinparam backgroundColor #FFFFFF
skinparam shadowing false
skinparam roundCorner 10
skinparam defaultFontName "Segoe UI"
skinparam ArrowColor #5A5A5A
skinparam ArrowFontColor #333333
skinparam ArrowFontSize 11
skinparam ActivityBackgroundColor #F7F9FC
skinparam ActivityBorderColor #7A93BE
skinparam ActivityFontColor #1F2933
skinparam ActivityDiamondBackgroundColor #FFF3D6
skinparam ActivityDiamondBorderColor #E0B400
skinparam NoteBackgroundColor #FFFBE6
skinparam NoteBorderColor #E0B400
skinparam NoteFontColor #5C4A00

title <一句话标题>

start
:步骤一;
if (条件?) then (是)
  :分支 A;
else (否)
  :分支 B;
endif
stop

@enduml
```

> **注意：活动图的空白小菱形**。`if/elseif/else` 和 `repeat...repeat while` 的每个分支汇合处，PlantUML 会渲染一个 24×24 的**空白小菱形**（分支收束点，无判断语义）。这是 beta activity 的固有行为，非 bug。用 legend 加图例说明即可（legend 块用 `endlegend` 收尾，**不是** `end note`）：
>
> ```plantuml
> legend right
>   |= 形状 |= 含义 |
>   | 带文字菱形 | 判断节点 (if/while 条件) |
>   | 空白小菱形 | 分支汇合点 (无判断语义, 仅收束多分支) |
> endlegend
> ```

### 4. 状态时序图（协程 / 多线程 / 事件循环）——用彩色激活条标出"运行 vs 挂起"

一眼看不清"什么时候在跑、什么时候在等"的时序图，统一用**彩色激活条**表达执行状态。适用于协程调度、事件循环、异步生成器、线程池/定时器等待等主题，直接套用本模板即可，无需重新描述风格。

**视觉约定：**

| 元素 | 写法 | 含义 |
|---|---|---|
| 运行中激活条 | `activate X #BF4520` | 红色竖条：任务正在运行，占用线程/CPU |
| 挂起激活条 | `activate X #B0B0B0` | 灰色竖条：任务挂起/休眠，让出线程等待事件 |
| 协程/工作参与者 | `participant "协程\nbrew_tea()" as A #DDF3E4` | 浅绿底 |
| 事件循环/调度器 | `participant "事件循环\nEvent Loop" as L #FFF3D6` | 浅黄底 |
| 转换层/中间层 | `participant "转换层\nstream_reply()" as S #DCE9FB` | 浅蓝底 |
| 消费者/主协程 | `participant "主协程\nmain()" as M` | 默认浅蓝底 |

**标准模板（直接复制改写）：**

```plantuml
@startuml 标题
!theme plain
skinparam backgroundColor #FFFFFF
skinparam shadowing false
skinparam defaultFontName "Segoe UI"
skinparam ArrowColor #5A5A5A
skinparam ArrowFontColor #333333
skinparam ArrowFontSize 12
skinparam SequenceParticipantBorderColor #7A93BE
skinparam SequenceParticipantBackgroundColor #DCE9FB
skinparam SequenceParticipantFontColor #1F2933
skinparam SequenceParticipantFontSize 14
skinparam SequenceLifeLineBorderColor #7A93BE
skinparam SequenceGroupBackgroundColor #F7F9FC
skinparam SequenceGroupBorderColor #7A93BE
skinparam SequenceGroupFontSize 12
skinparam NoteBackgroundColor #FFFBE6
skinparam NoteBorderColor #E0B400
skinparam NoteFontColor #5C4A00
skinparam NoteFontSize 12

title <一句话标题>

participant "主协程\nmain()" as M
participant "协程\nbrew_tea()" as A #DDF3E4
participant "事件循环\nEvent Loop" as L #FFF3D6
participant "定时器\nsleep" as T

== 1. 调度运行 ==

L -> A : 从就绪队列取出并运行
activate A #BF4520
A -> L : await sleep(1)：注册定时器、让出控制权
deactivate A
L -> A : A 挂起休眠（等待 1 秒定时器）
activate A #B0B0B0

== 2. 唤醒恢复 ==

deactivate A
L -> A : 定时器到期，重新入队并恢复执行
activate A #BF4520
A --> L : return 结果
deactivate A

note over M, T
  单线程中同一时刻只有一个任务在运行；
  A 的等待在 select() 期间不占线程。
  红色竖条：任务运行中；灰色竖条：挂起休眠（不占线程）。
end note

@enduml
```

**硬性语法限制（在线渲染 HTTP 400 踩坑结论）：**

- **`deactivate` 与下一次 `activate` 之间必须有消息**：同一参与者不能 `deactivate X` 后紧跟 `activate X`（没有任何消息行会直接 HTTP 400）。挂起写法的固定套路是：
  ```plantuml
  deactivate A
  L -> A : A 挂起休眠（等待 1 秒定时器）
  activate A #B0B0B0
  ```
  恢复同理：
  ```plantuml
  deactivate A
  L -> A : A 重新入队并恢复执行
  activate A #BF4520
  ```
- **激活条颜色可反复切换**：红 → 灰 → 红 → …… 只要每次切换都隔着一条消息即可。
- **`note over` 不要夹在 `deactivate` 与 `activate` 之间**：统一放在图末尾（所有激活序列结束后），或放在激活序列之外的空白阶段。图例说明就写在末尾这条 note 里。
- **嵌套调用**：A 调用 B 期间，B 先 `activate B #BF4520`，再 `deactivate A` 表示 A 让出/等待；B 返回后按"消息 → `activate A`"恢复 A，不要对 A 做无消息的连续切换。
- **多个参与者同时挂起**：各自 `activate X #B0B0B0` 即可，表示同时都在等（如上游等待 + 转换层等待）。
- **图例固定句**：底部 note 末尾统一写 `红色竖条：<角色>运行中；灰色竖条：挂起休眠（不占线程）。`，`<角色>` 按主题替换为"任务"/"协程"/"生成器"/"线程"。

**可读性建议：**

- 所有字号不低于 12：`ArrowFontSize 12`、`SequenceParticipantFontSize 14`、`SequenceGroupFontSize 12`、`NoteFontSize 12`。
- **不要给消息逐段手动 `\n`**：时序图消息没有边框，长文本会自动撑宽整张图，左右留白更舒展；只在语义分段（如"代码 + 说明"、"事件名 + 内容"）时用一次 `\n`。把每条消息都拆成多行会把图压窄、显得拥挤。
- 用 `== 阶段名 ==` 分隔步骤；每个阶段内按"发起 → 运行 → 挂起/切换 → 唤醒"推进，读者能顺着激活条颜色变化看出状态流转。
- **与时序图互补**：时序图表达因果顺序与状态切换；若要表达"并发任务重叠了多少、耗时占比如何"，用 `diagram-design` 额外画一张执行时间线（甘特式条带）嵌在时序图旁边，不要试图用时序图表达时长比例。
## 图类型选择决策表

| 要表达的内容 | 首选图类型 | 备注 |
|---|---|---|
| 多角色之间的消息往返（请求/响应） | **时序图** | 最稳定，天然适合"通信" |
| 协程/线程/异步任务的运行、挂起、恢复过程 | **状态时序图（时序图 + 彩色激活条）** | 红条=运行、灰条=挂起，套用第 4 节模板 |
| 并发任务的耗时重叠、时间占比 | **diagram-design 时间线图** | 时序图不表达时长比例，与状态时序图配合使用 |
| 分层架构、模块拓扑、包含关系 | **组件图（rectangle）** | 嵌套 rectangle 表达层级 |
| 流程、分支、循环 | **活动图** | 分支汇合处的空菱形用 legend 说明 |
| 两个方案对比 | **组件图 + @inject:divider** | 中间虚线分隔 |
| 状态转换 | **状态图（state）** | 未实测限制, 谨慎 |

## render-puml.mjs 脚本说明

- **位置**：`scripts/render-puml.mjs`（零依赖 ESM，仅用 Node 内置 `fs/path/zlib/https`）
- **原理**：实现 PlantUML 编码算法（UTF-8 → raw deflate → 自定义 base64），拼成 `plantuml.com/plantuml/svg/<encoded>` URL，GET 取回 SVG
- **输出**：默认写到每个 puml 同级的 `img/`；`--out-dir` 统一覆盖
- **后处理**：默认开启 `@inject:divider` 注入；`--no-dividers` 关闭
- **用法**：

  ```bash
  node scripts/render-puml.mjs <puml> [puml...] [--out-dir <dir>] [--no-dividers]
  ```

复制到目标项目后即可用，无需 `npm install`。

## 注意事项

- **保留 .puml 源文件**：SVG 是产物，改图要改源再重渲染。不要手改 SVG。
- **编码算法固定**：PlantUML 用自定义字符集 `0-9A-Za-z` 在前（非标准 base64），勿改 `ALPHABET`。
- **在线服务局限**：无法本地校验语法，错误只能通过 HTTP 400 或返回非 SVG 反馈。复杂图建议先用最小用例验证语法再加内容。
- **激活条状态切换**：同一参与者 `deactivate X` 后不能紧跟 `activate X`（中间没有消息会 HTTP 400），必须先插一条消息（如 `L -> A : A 挂起休眠`）再激活；`note over` 也不要夹在两者之间。
- **回归验证**：改了脚本逻辑后，重渲染既有 puml 并 `diff` 旧 SVG，确认字节一致（输出路径/编码/divider 逻辑不应产生 diff）。
