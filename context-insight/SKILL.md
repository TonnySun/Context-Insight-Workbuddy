---
name: context-insight
version: 1.1.2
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
| **实时服务** | `render.py --serve --port 8765` | 绑定 `127.0.0.1`，浏览器访问 `http://127.0.0.1:8765`；首次加载 / 切回页面 / 10 秒自动 / 手动刷新现场重采；按 jsonl 文件指纹（mtime+size）只重读变化的会话，其余复用缓存 |

## 能力边界（务必先读，避免误导用户）

本地数据源**只有**这些，必须在输出中如实说明：

| 数据 | 来源 | 粒度 |
|---|---|---|
| **逐轮 token usage** | `~/.workbuddy/projects/**/*.jsonl` | **逐轮真实记录**：input/output/total + cached/reasoning 拆分 + 模型 + 抬头文本 |
| **轮次/步数/技能/工具/命令/真实事件计数/最后消息** | 同上（`conversationRequestId`、`function_call.name`、`arguments`、`timestamp`、消息 `content`） | 事件级，用于九类构成、四个排行、卡片 |
| **压缩事件** | 同上（providerData.compactionId） | 事件级：类型/触发/压缩时上下文 token |
| **Agent 编队** | 同上（`function_call name='Agent'` 的 arguments + `function_call_result.name='Agent'` 的 output.text） | 调用级：name/subagent_type/description/prompt + 完成摘要；只画一层主会话→子 Agent |
| 上下文占用 used/size | `workbuddy.db` → `session_usage` | 每会话**最后一次快照**，非累计消耗 |
| 会话积分 | `session_usage.credit_json` | 逐次请求的积分数（部分模型不记），用于会话卡片/详情 |
| **逐日账单** | 逐轮存档 `providerData.rawUsage.credit` + 事件 `timestamp` | **逐轮真实积分/token，按事件真实时间归日**；用于区间用量与每日账单。注意 `render.py` 旧的 daily 按会话 updated 日整笔归因，口径不准，不用于账单 |
| 会话元数据 | `workbuddy.db` → `sessions` | 标题/模型/时间/模式；**只取当前账号会话** |
| **分组（真实空间）** | `sessions.space_id → spaces.name` | WorkBuddy 界面分组就是空间；`group_id/group_title` 宿主目前全空，不作为来源；无空间归入「默认分组」 |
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
- 真实计费成本 / 金额（全量核查 workbuddy.db 全部表 + projects/audit-log/diagnostics 逐层字段，无任何 cost/price/amount/金额字段）：账单里的「现金」一律显示「—（无账单字段）」，不估算、不换算；积分是真实记录，但不是账单金额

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

然后浏览器打开 `http://127.0.0.1:8765`。服务只绑回环地址，不对外暴露。页面在首次加载、`visibilitychange`（切回标签页）、`window.focus`、**10 秒自动轮询**（顶部可开关，页面在后台时暂停）、手动点「↻ 刷新」时请求 `/api/snapshot` 现场重采；服务端 10 秒缓存，前端切回 3 秒去重，避免频繁请求。

**局部采集**：每个会话一个独立 jsonl（`~/.workbuddy/projects/**/*.jsonl`）。实时服务按 `(mtime_ns, size)` 文件指纹判定变化——只重读变化的会话文件，未变化的复用上次解析结果；`sessions.status='working'` 的活跃会话会随写入被检测并重读。看板顶部「采集状态」条显示真实统计（N 个重读 / M 个复用）。注意：KPI / 排行 / 热力图是跨会话聚合，只要有会话变化就要整体重算，因此是「局部采集 + 整体重算」，省的是最耗时的文件解析（避免每次全量扫 100+ 文件含几十 MB 大文件）。口径与全量采集逐会话一致（已验证）。Ctrl+C 停止服务。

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
- DSH 式主界面：六宫格 KPI、区间用量趋势、活跃度热力图、Token 统计、真实事件计数替代视图、四个排行卡、卡片式会话列表；Token 按业界约定 **k / M / B / T 自适应**（1e3/1e6/1e9/1e12），不再固定 M
- 点击会话卡片进入详情页：上下文统计 / Token 统计 / 上下文时间线 / 上下文窗口 / 用量明细 / 上下文文件 / 命令执行 / Agent 编队，分区块可展开
- 右上角可切日期范围；会话区可搜索会话/分组、归档筛选和三种排序
- 关键口径：累计 Token 来自逐轮真实 usage；`session_usage.used/size` 只是最后快照；费用、内容块级耗时、系统提示词/工具 schema、逐文件 token 清单均无真实字段，如实标注不可得

## 看板包含的能力

**主界面顶部**
- 右上角日期范围：自定义起止日期 + 「今天 / 近 7 天 / 近 30 天」，切换后所有区块和会话列表同步刷新
- 六宫格 KPI：全部会话（含归档数）、Token 消耗（k/M/B/T 自适应）、**费用账单（积分真实 + 现金 —）**、缓存命中、工具调用、活跃时长（不可得，改真实事件计数）
- **区间用量**：随右上角「今天 / 近 7 天 / 近 30 天」切换，显示所选区间 Token + 积分 + 现金；Token 柱状 + 积分折线；下方「每日账单明细」默认折叠，展开后限高滚动、表头固定、点日期下钻到单日，展开状态跨日期切换保持
- 活跃度热力图支持按日筛选与「会话 / Token 消耗」切换
- **Token 统计环**：九类构成，总量真实、分项按内容长度分摊估算；系统提示词/工具定义未落盘，其他无独立记录
- **耗时统计替代视图**：本地无内容块级计时，改为模型往返 / 工具执行 / 压缩事件 / 工具步数真实事件计数
- **四个排行卡**：项目分布（按累计 token）、技能加载、工具调用、命令执行
- 实时状态徽章：🟢 实时连接 / 🟡 连接中 / ⚪ 静态快照；显示数据更新时间、自动刷新开关（10 秒，可关）、手动刷新按钮
- 采集状态条：局部采集真实统计（N 个文件重读 / M 个复用缓存 / 总数），活跃会话在卡片上标「● 活跃」

**会话区（卡片式，非表格）**
- 右上角：搜索框「搜索会话 / 分组…」+ 归档下拉（全部会话（显示已归档）/ 隐藏已归档 / 仅显示已归档）+ 排序切换（最近更新 / Token 总用量 / 当前上下文）
- 会话列表下方按**分组**展示 chips：采集时按 `sessions.space_id → spaces.name` 取当前账号的真实空间名，无空间归入「默认分组」；只显示当前账号会话（本地库可能混入其他账号数据）；归档状态保存在浏览器 localStorage
- 每张卡片：标题、分组标签、更新时间、活跃/归档标记、上下文占用率环、累计 Token（k/M/B/T 自适应）、轮次、真实积分、最后一句消息摘要
- 点击卡片进入会话详情；卡片上的「归档 / 取消归档」按钮会立即影响上面的归档筛选

**会话详情页（点击卡片进入，分区块可展开）**
- 上下文统计 / Token 统计 / 上下文时间线图 / 上下文窗口（本轮）/ 上下文用量明细
- 上下文文件：如实说明本地无法提供 DSH 的文件级 token 快照，只展示真实 File Activity 事件
- 命令执行：真实 command 事件，无伪造耗时
- Agent 编队：来自 `function_call name='Agent'` 的 arguments 与 `function_call_result` 完成摘要，只画「主会话 → 子 Agent」一层，不虚构嵌套关系

## 数据口径（必须如实告知用户）

- **累计 Token / 轮次 / 步数 / 技能 / 工具 / 命令 / 最后消息**：来自逐轮存档的**真实**记录。
- **Token 显示单位**：按业界约定自动切换 k(1e3) / M(1e6) / B(1e9) / T(1e12)，不固定 M；定价以 M（每百万 token）为事实标准，累计用量过 10 亿时用 B 更易读。该换算只作用于展示层，底层始终保存裸整数 token。
- **九类构成**：把每轮真实 `inputTokens` 按各类消息**内容长度占比**分摊（估算，非逐元素精确计价）；模型回复/思考用真实 `outputTokens` / `reasoning_tokens`。
- **活动与响应**：真实事件对计数——`function_call → function_call_result` 记一次工具执行，`function_call_result → reasoning / function_call` 记一次模型往返。**不含任何耗时秒数**。
- **系统提示词 / 工具定义**：宿主未落盘，显示为 0 并标注「未落盘」；**其他开销**：本地无独立记录，显示 0 并标注「无独立记录」；其余类别的 0 值标注「本次无数据」。不得把任何 0 值混称「未落盘」。
- **活跃热力图**：按会话更新日的累计 Token 加权，完整铺满近 8 周 56 格，无活动日为浅灰。
- **占用率环**：`session_usage.size` 为 0（无快照）时显示「—」而非 0.0%，避免被误读为「占用 0%」。
- **账单（积分 + 现金）**：积分来自 `session_usage.credit_json`（会话级）与 `providerData.rawUsage.credit` 逐轮事件（每日账单），均为真实记录但**非账单金额**；现金部分宿主无任何金额字段，一律显示「—（无账单字段）」，不估算、不换算。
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

**Q：能否展示精确的逐元素上下文计价、真实费用金额？**
A：不能。宿主没有逐元素 token 计价，也没有任何成本 / 单价 / 金额字段（已全量核查数据库全部表与全部日志字段）；看板只给按内容长度分摊的估算构成，账单里的现金如实显示「—（无账单字段）」。积分是真实记录但不是钱，不要换算。

**Q：每日账单的积分是怎么算的？为什么和别的统计对不上？**
A：每日账单逐轮读取 `providerData.rawUsage.credit` 并按事件的毫秒时间戳归日，是真实消耗发生日；会话卡片/详情的积分来自 `session_usage.credit_json` 按请求汇总。两者落盘路径不同，可能存在小差异，属正常，不做强行对齐。

**Q：静态 HTML 双击打开后数据不更新？**
A：这是正常的——静态快照的数据内嵌在文件里。要打开 / 切回自动刷新，请启动 `--serve` 本地服务并访问 `http://127.0.0.1:8765`。

## Resources

### scripts/
- `collect.py`：统一数据采集器（只读），`collect_all()` 供服务模式复用
- `render.py`：看板渲染器 + 本地实时服务（`/`、`/api/snapshot`）

### assets/
- `dashboard_template.html`：看板 HTML 模板（含 `__DASH_DATA__` 占位符）
