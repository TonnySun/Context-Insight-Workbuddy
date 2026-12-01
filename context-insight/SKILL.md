---
name: context-insight
version: 1.1.0
author: 德哥聊AI
display_name: Context Insight · WorkBuddy 上下文洞察
display_name_en: Context Insight - WorkBuddy Context Observer
description: WorkBuddy 上下文与 Token 用量洞察插件（对标 dsh-context）。当用户说「打开看板 / 打开上下文看板 / 看上下文统计 / 启动看板 / 关闭看板」，或询问 token 消耗、上下文占用、用量统计、成本/积分、会话画像、文件活动、模型切换、哪个会话烧得多、上下文是否快满、生成用量看板/仪表盘/报告，或说 "/context" 时应触发。读取本地 workbuddy.db、逐轮对话存档 ~/.workbuddy/projects/**/*.jsonl、审计日志、诊断日志，生成看板：离线单文件快照，或绑定 127.0.0.1 的实时服务（打开/切回即刷新）；说打开看板时会自动探测并在未启动时拉起本地服务。
description_zh: 把 WorkBuddy 本地的逐轮 Token 用量、上下文占用、会话画像、技能/工具/命令活动聚合成可视化看板。提供离线单文件快照与本机实时服务两种形态；严格区分真实数据与估算，宿主未落盘的指标（精确上下文计价、费用、耗时）如实标注不可得。
description_en: Aggregate local WorkBuddy token usage, context occupancy, session profiles and tool activity into a visual dashboard. Offers an offline single-file snapshot and a loopback-only live service. Clearly separates real data from estimates and marks host-unavailable metrics (exact context pricing, cost, timing) as unavailable.
agent_created: true
---

# Context Insight

## Overview

对标 DeepSeek Harness 的 `dsh-context` 插件，为 WorkBuddy 提供「上下文可观测性」：把本地散落的用量与事件数据聚合成一个可视面板，回答「上下文被什么占用、token/积分花在哪、agent 做了什么」。

两种产物形态：

| 模式 | 命令 | 特点 |
|---|---|---|
| **离线快照** | `collect.py` + `render.py --data --out` | 单文件 HTML，数据内嵌，不联网、不依赖 CDN；双击可看，但数据不自动更新 |
| **实时服务** | `render.py --serve --port 8765` | 绑定 `127.0.0.1`，浏览器访问 `http://127.0.0.1:8765`；首次加载 / 切回页面 / 手动刷新现场重采，10 秒去重缓存 |

## 能力边界（务必先读，避免误导用户）

本地数据源**只有**这些，必须在输出中如实说明：

| 数据 | 来源 | 粒度 |
|---|---|---|
| **逐轮 token usage** | `~/.workbuddy/projects/**/*.jsonl` | **逐轮真实记录**：input/output/total + cached/reasoning 拆分 + 模型 + 抬头文本 |
| **轮次/步数/技能/工具/命令/真实事件计数/最后消息** | 同上（`conversationRequestId`、`function_call.name`、`arguments`、`timestamp`、消息 `content`） | 事件级，用于九类构成、四个排行、卡片 |
| **压缩事件** | 同上（providerData.compactionId） | 事件级：类型/触发/压缩时上下文 token |
| 上下文占用 used/size | `workbuddy.db` → `session_usage` | 每会话**最后一次快照**，非累计消耗 |
| 积分记录 | `session_usage.credit_json` | 逐次请求的积分数（部分模型不记） |
| 会话元数据 | `workbuddy.db` → `sessions` | 标题/模型/工作区/时间/模式 |
| 文件与命令事件 | `~/.workbuddy/audit-log/*.jsonl` | 事件级（file-safety / command-safety） |
| 模型切换事件 | `~/.workbuddy/diagnostics/*.jsonl` + 逐轮存档 | 事件级 |
| 轮次中断 | `session_turn_interruptions` | 事件级 |
| 当前会话 id | 宿主环境变量 `CODEBUDDY_SESSION_ID` / `CLAUDE_SESSION_ID` | 取不到就不标，**不用「最近更新」臆测** |

逐轮 usage 的 JSONL 结构：事件 `type` 为 `function_call` / `message`，字段在 `providerData.usage`：
`requests` / `inputTokens` / `outputTokens` / `totalTokens` / `inputTokensDetails[].cached_tokens` / `outputTokensDetails[].reasoning_tokens`；压缩事件带 `compactionId` / `compactType` / `compactionTrigger` / `contextTokens`。采集时只取 `sessions` 表登记的 session id，每个会话保留最近 600 条。

**仍做不到**（宿主未落盘，不要编造）：
- 逐元素精确计价的上下文细分：**系统提示词 / 工具定义**两项未落盘，看板显示为 0 并标注「未落盘」；「其他开销」本地无独立可归因记录，显示 0 并标注「无独立记录」。其余各类是按消息内容长度占比的**分摊估算**，不是 tokenizer 精确结果。
- **精确耗时统计（含所谓「等用户」）**：本地只有事件时间戳，没有内容块级起止时间，相邻事件间隔 ≠ 模型处理耗时。历史版本据此归因出「模型等待 / 等用户」，其中「等用户」大部分其实是用户离开后的空闲，还混入记账与文件快照事件的间隔，属误导性指标，**已彻底移除**。改为统计真实事件对次数（调用→结果、结果→下一轮）。
- 工具结果剪枝(prune)事件
- 模型可见消息列、单次请求组装明细（Context Browser）
- 真实计费成本 / 预估费用（只有本地积分，且非账单）：卡片与抽屉均如实显示「—（无账单数据）」

注意：**逐轮 token usage 是有落盘的**，Token Trend / Step brief / 压缩事件都基于真实记录，不要说成「做不到」。用户若问上面这些，明确说明是宿主未落盘所致，而非插件缺陷。

### 打开看板的入口（真实能力边界）

**WorkBuddy 界面内的入口**：用 `present_files` 传实时服务地址（`http://127.0.0.1:<实际端口>`），即可在右侧结果区的「网页」页签打开看板。该页签支持多开、保持各自浏览状态、带刷新入口；页面自身也会在打开 / 切回时自动重采。结果区网页页签是否跨会话保留，官方文档未提及，**不要承诺永久固定**。

**关于侧边栏**：WorkBuddy 侧边栏只有任务列表，**没有给插件开放自定义按钮位**，无法在侧边栏放一个"点开就是看板"的按钮，不要声称能做到。侧边栏有原生的「置顶」区（任务右键 → 置顶），但那是固定**对话**，不是固定**页面**——两者要区分清楚，不要用置顶对话冒充页面入口。

**默认 port 与端口顺延**：实时服务默认 8765，被占用会自动顺延到下一个空闲端口（最多 20 个），同时把实际地址写到系统临时目录的 `context-insight-service-url.txt`，仅供人工/脚本排查参考。**看板页面不依赖这个文件，也不写死端口**：模板内置探测逻辑，打开时会依次尝试 `http://127.0.0.1:8765`–`8794` 命中实际服务，所以端口顺延后双击 HTML 仍能自动连上（已用干净浏览器验证 file:// 场景）。离线快照（服务未启动）则显示生成时刻的内嵌数据并标「⚪ 静态快照」，点刷新会重新探测。

> 本 Skill 包含 `SKILL.md` + `scripts/` + `assets/`。一键启动用跨平台的纯源码脚本 `scripts/start_server.py`（探测服务→没起就启动→打开浏览器，`python start_server.py` 即可，Windows/macOS/Linux 通用）。最省事的入口是直接把 `http://127.0.0.1:8765` 用 `present_files` 打开为结果区网页页签，或双击生成的 HTML 让其自动探测端口。

## 打开看板（用户说「打开看板 / 打开上下文看板 / 看上下文统计」时执行）

用户想看实时看板、但不确定服务是否在跑时，按下面顺序做，全程自动、不要反问：

1. **探测服务**：从 8765 到 8794 逐个 `curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:<port>/api/snapshot?probe=1`，找到返回 200 的端口即为 `<实际端口>`。注意 `/dev/null` 是 Git Bash / macOS / Linux 写法；Windows CMD 用 `nul`、PowerShell 可用 `$null` 或对 `curl` 直接取 `%{http_code}` 不重定向。按当前 shell 选对应写法。
2. **没跑就启动**：若全部无响应，后台启动 `python "<SKILL_DIR>/scripts/render.py" --serve --port 8765`（Windows 下用 `start "" /min python ...` 或 PowerShell `Start-Process -WindowStyle Hidden`），等 3-5 秒后重新探测确认拿到 `<实际端口>`。服务只绑回环、不对外。`python` 取 PATH 中的解释器即可——WorkBuddy 自带 Python 默认在 PATH（`~/.workbuddy/binaries/python/versions/*/`），一般无需额外安装；若确实找不到，用 `python3` 或该自解释器绝对路径。脚本只用标准库，无第三方依赖。
3. **在 WorkBuddy 内打开**：用 `present_files` 传 `http://127.0.0.1:<实际端口>`，作为结果区「网页」页签打开。不要只在文字里给链接。
4. **说明状态**：一句话告诉用户服务是新拉起的还是复用的，以及页面打开/切回/点刷新都会现场重采。

也可运行跨平台启动器 `python "<SKILL_DIR>/scripts/start_server.py"`——它内置「探测→没起就启动→打开浏览器」全流程，Windows/macOS/Linux 通用、不写死路径。若想从开始菜单一键打开，可自行创建一个快捷方式指向该命令（安装包不含快捷方式，需用户自己建）。

## 关闭看板（用户说「关闭看板 / 停掉看板」时执行）

1. 先确认哪些端口在跑：对 8765–8794 探测 `/api/snapshot?probe=1`，记录返回 200 的端口。
2. 找到 `render.py --serve` 进程：Windows 用 `Get-CimInstance Win32_Process -Filter "name='python.exe'" | Where-Object {$_.CommandLine -like '*render.py*--serve*'}`；macOS/Linux 用 `ps aux | grep '[r]ender.py --serve'`。**务必核对命令行含 `render.py` 和 `--serve`，只停看板服务，不要误停其它 Python 进程。**
3. 停止进程（Windows `Stop-Process -Id <PID> -Force`；macOS/Linux `kill <PID>`）。
4. 清理残留地址文件 `tempfile.gettempdir()/context-insight-service-url.txt`（强杀可能残留）。
5. 结果区已打开的网页页签无法由 Agent 关闭，提示用户手动点页签 × 关闭。
6. 一句话回报：服务已停、页签需手动关。下次说「打开看板」会自动重新拉起。

## Quick Start

### 离线快照（默认）

```bash
SKILL_DIR="<本 skill 目录的绝对路径>"
DATA="$TEMP/ctx-insight-data.json"
OUT="<工作区>/Context-Insight-看板.html"

python "$SKILL_DIR/scripts/collect.py" --out "$DATA"
python "$SKILL_DIR/scripts/render.py" --data "$DATA" --out "$OUT" --scope all
```

Windows 用户把 `SKILL_DIR` 与 `DATA` 换成实际路径即可（`$env:TEMP` 是系统临时目录，不要写死某个用户名）：

```powershell
$SKILL_DIR = "$env:USERPROFILE\.workbuddy\skills\context-insight"
$DATA = "$env:TEMP\ctx-insight-data.json"
python "$SKILL_DIR\scripts\collect.py" --out $DATA
python "$SKILL_DIR\scripts\render.py" --data $DATA --out "<工作区>\Context-Insight-看板.html"
```

渲染后用 `present_files` 打开 HTML。临时 JSON 放在系统临时目录，不要放进用户工作区。

### 实时服务（打开 / 切回即刷新）

```bash
python "$SKILL_DIR/scripts/render.py" --serve --port 8765
```

然后浏览器打开 `http://127.0.0.1:8765`。服务只绑回环地址，不对外暴露。页面在首次加载、`visibilitychange`（切回标签页）、`window.focus`、手动点「↻ 刷新」时请求 `/api/snapshot` 现场重采；服务端 10 秒内复用缓存，前端 3 秒内去重，避免频繁扫盘。Ctrl+C 停止服务。

**端口占用**：若默认端口 8765 已被占用，服务会自动顺延到下一个空闲端口（最多试 20 个），并把实际地址写到系统临时目录的 `context-insight-service-url.txt`（`tempfile.gettempdir()`，跨用户隔离、可写）、同时打印到 stderr。看板页面会自动探测 8765–8794 端口段找到实际服务，无需读该文件或写死端口；该文件仅供人工/脚本参考，服务正常停止时自动删除（被强杀可能残留，读取前需校验地址可用）。

## Workflow

### Step 1: 采集

运行 `scripts/collect.py`。它只读打开数据库（`mode=ro`），不会修改 WorkBuddy 数据。输出统一 JSON 到 `--out` 指定路径。

参数：
- `--out`：JSON 输出路径（必填，避免刷屏）

采集器自动处理：数据库表缺列、JSON 字段损坏、审计日志编码异常、事件过多（截断到合理上限）。

### Step 2: 渲染 / 启动服务

运行 `scripts/render.py`，参数：
- `--data`：上一步的 JSON（离线模式必填）
- `--out`：HTML 输出路径（离线模式必填）
- `--scope`：`all`（默认）/ `7d` / `30d` / `recent`（近14天）
- `--serve`：启动本地实时服务（此时 `--data` / `--out` 可省略）
- `--port`：服务端口，默认 8765

渲染器在 Python 侧做聚合，把结果注入 `assets/dashboard_template.html` 的 `__DASH_DATA__` 占位符。JSON 注入前把 `< > &` 转成 unicode 转义，前端动态文本统一 `esc()`，防止 XSS / 白屏。

### Step 3: 展示与解读

离线快照用 `present_files` 打开；实时服务给出 `http://127.0.0.1:8765` 地址。简要说明：
- 跨会话仪表盘：KPI、Token 构成环、**活动与响应真实事件计数**、四个排行卡、活跃热力图、卡片式会话列表
- 点任一会话卡片 → 打开 Context 面板：Stats / Token Trend / 上下文构成 / File Activity / 命令活动 / Events
- 关键口径：累计 Token 来自逐轮真实 usage；`session_usage.used/size` 只是最后快照，仅用于占用率环；积分非账单，费用不可得；耗时统计已移除

## 看板包含的能力

**顶部统计区**
- KPI 带（4 项）：会话、累计请求 Token、逐轮请求、压缩事件，每项带真实口径副标题
- **Token 构成环**：九类构成（系统提示词/工具定义/用户消息/注入内容/技能注入/工具调用/模型回复/模型思考/其他开销），每类给占比与 token 数，0 值区分「未落盘 / 无独立记录 / 本次无数据」
- **活动与响应**（4 项真实事件计数）：模型往返/生成、工具执行、工具步数、逐轮请求；**不是模型计时**
- **四个排行卡**：项目分布（按累计 token）、技能加载、工具调用、命令执行
- 近 8 周 Token 活跃热力图（完整 56 格日历条）
- 顶部「数据口径」默认收起为一行摘要，可点「展开详细说明」查看完整口径
- 实时状态徽章：🟢 实时连接 / 🟡 连接中 / ⚪ 静态快照；显示数据更新时间与手动刷新按钮

**会话区（卡片式，非表格）**
- 每张卡片：标题、**当前会话标记**、相对时间、模型标签、轮次/步数/日期、带语义标签的上下文占用率环、累计 Token 总用量、预估费用占位、最后一句消息摘要（不显示假精度的缓存/推理/积分/工具次数）
- 筛选：全部 / 近 7 天 / 近 30 天；搜索标题与工作区
- 排序：最近更新 / Token 总用量 / 步数 / 当前上下文

**会话抽屉（点卡片打开）**
- Stats：轮次/步数/累计 token/输入输出/缓存推理/快照/压缩/积分/工作区，及本会话技能与工具
- **Token Trend**：逐轮 input/output 堆叠柱，**✂ 压缩事件钉在发生的柱上**，悬停看明细
- **Step brief**：最近 12 轮抬头文本与每轮 token 拆分
- **上下文构成**：九类堆叠条（分摊估算）+ 活动与响应真实事件计数（本会话），**无耗时构成**
- File Activity / 命令活动 / Events（模型切换、中断、逐轮模型序列）

## 数据口径（必须如实告知用户）

- **累计 Token / 轮次 / 步数 / 技能 / 工具 / 命令 / 最后消息**：来自逐轮存档的**真实**记录。
- **九类构成**：把每轮真实 `inputTokens` 按各类消息**内容长度占比**分摊（估算，非逐元素精确计价）；模型回复/思考用真实 `outputTokens` / `reasoning_tokens`。
- **活动与响应**：真实事件对计数——`function_call → function_call_result` 记一次工具执行，`function_call_result → reasoning / function_call` 记一次模型往返。**不含任何耗时秒数**。
- **系统提示词 / 工具定义**：宿主未落盘，显示为 0 并标注「未落盘」；**其他开销**：本地无独立记录，显示 0 并标注「无独立记录」；其余类别的 0 值标注「本次无数据」。不得把任何 0 值混称「未落盘」。
- **活跃热力图**：按会话更新日的累计 Token 加权，完整铺满近 8 周 56 格，无活动日为浅灰。
- **占用率环**：`session_usage.size` 为 0（无快照）时显示「—」而非 0.0%，避免被误读为「占用 0%」。
- **预估费用**：宿主无成本 / 单价字段，一律显示「—（无账单数据）」，不做假估算。
- **当前会话**：只认宿主环境变量 `CODEBUDDY_SESSION_ID` / `CLAUDE_SESSION_ID`；取不到就不标，不用「最近更新」冒充。
- **命令执行排行**：`_first_program()` 会整段跳过 `cd` / `export` / `source` / 控制结构等环境准备子命令，避免把目录路径末段当成程序名。

## 常见问题

**Q：为什么 token 数和 dsh-context 的累计消耗对不上？**
A：WorkBuddy 的 `session_usage.used` 是会话最后一次上下文快照，不是逐轮累计。看板已标注。

**Q：为什么某会话没有积分明细？**
A：部分模型（如某些免费额度模型）不记积分；这是数据源特性。

**Q：文件活动为什么是 file-safety 事件而不是具体 diff？**
A：审计日志只记录安全判定事件与路径/命令预览，不含文件内容差异。

**Q：能否展示逐轮 Token 曲线和压缩事件？**
A：能。逐轮 input/output usage 与 `compactionId` 都真实落盘，看板的 Token Trend 与 ✂ 压缩钉点即基于此。

**Q：能否展示精确耗时 /「等用户」时长？**
A：不能。本地只有事件时间戳，没有内容块级计时，相邻事件间隔不等于处理耗时。历史版本把它包装成「模型等待 / 等用户」是误导，已移除；改用真实事件计数。

**Q：能否展示精确的逐元素上下文计价、真实预估费用？**
A：不能。宿主没有逐元素 token 计价，也没有成本 / 单价字段；看板只给按内容长度分摊的估算构成，费用如实显示「—（无账单数据）」。不要虚构。

**Q：静态 HTML 双击打开后数据不更新？**
A：这是正常的——静态快照的数据内嵌在文件里。要打开 / 切回自动刷新，请启动 `--serve` 本地服务并访问 `http://127.0.0.1:8765`。

## Resources

### scripts/
- `collect.py`：统一数据采集器（只读），`collect_all()` 供服务模式复用
- `render.py`：看板渲染器 + 本地实时服务（`/`、`/api/snapshot`）

### assets/
- `dashboard_template.html`：看板 HTML 模板（含 `__DASH_DATA__` 占位符）
