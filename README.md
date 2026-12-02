# Context Insight

WorkBuddy 上下文与 Token 用量洞察插件。把本机 WorkBuddy 散落的用量与事件数据聚合成可视化看板，回答「上下文被什么占用、Token 花在哪、Agent 做了什么」。

**版本：v1.1.2 · 作者：德哥聊AI**

> **压缩包对应关系**：`context-insight.zip`（标准提审包）与 `context-insight-免解压版.zip`（拖入 WorkBuddy「添加技能」用）均为 **v1.1.2**，与本源码目录同步。后续升级版本时，源码与 zip 必须一起重新打包，避免出现「源码新版、zip 旧版」的不一致。

> **v1.1.2 更新（实时性 + DSH 式主界面 + 账单）**：看板新增 10 秒自动刷新（顶部可开关，页面切后台暂停）；采集按 jsonl 文件指纹局部更新，只重读变化的会话文件。主界面改为 DSH 式分区块：右上角日期范围（自定义 + 今天 / 近 7 天 / 近 30 天）、六宫格 KPI（Token 按 k/M/B/T 自适应）、**费用账单（积分真实 + 现金 —）**、**区间用量随日期范围切换显示 Token + 积分 + 现金，附默认折叠的每日账单明细**、活跃度热力图、Token 统计、真实事件计数替代视图、四个排行卡；会话区支持搜索、归档筛选和最近更新 / Token 总用量 / 当前上下文排序；按真实空间分组展示（`sessions.space_id → spaces.name`），只显示当前账号会话，无空间归入默认分组。点击会话卡片进入详情页，含 Agent 编队。详见 `context-insight/SKILL.md`。

## 能力

- **DSH 式主界面**：六宫格 KPI（含费用账单）、区间用量与每日账单（跟随日期范围，明细默认折叠可展开）、活跃度热力图、Token 统计、真实事件计数替代视图、项目 / 技能 / 工具 / 命令排行
- **会话区**：搜索会话 / 分组、归档筛选（全部 / 隐藏已归档 / 仅显示已归档）、最近更新 / Token 总用量 / 当前上下文排序、按分组 chips
- **会话详情页**：点击卡片进入，含上下文统计、时间线、命令执行、Agent 编队等分区块
- **两种形态**：
  - 离线快照：单文件 HTML，数据内嵌，不联网、不依赖 CDN
  - 实时服务：绑定 `127.0.0.1`，打开 / 切回页面自动重采（10 秒去重缓存）
- **诚实口径**：严格区分真实数据与估算；耗时统计（「等用户」等误导性指标）已移除，改真实事件计数；账单分积分（逐轮 `rawUsage.credit` 真实归日）与现金（宿主无任何金额字段，显示 —），不做金额换算

## 安装

### 方式一：从 WorkBuddy 技能市场
在 WorkBuddy 对话里说「搜索并安装 context-insight skill」（上架后可用）。

### 方式二：手动安装
把本仓库的 `context-insight/` 目录复制到 `~/.workbuddy/skills/` 下即可。

## 打开看板（三种入口）

看板数据来自本机、需要本地服务实时采集。三种入口任选，都会**自动检测服务、没启动就自己拉起**：

1. **在 WorkBuddy 里说一句话**：说「打开看板 / 打开上下文看板」或 `@context-insight`，Skill 会自动探测服务（8765–8794）、未启动则后台启动，然后在结果区「网页」页签打开 `http://127.0.0.1:<实际端口>`。
2. **跨平台启动器**：在 Skill 目录运行 `python scripts/start_server.py`（Windows/macOS/Linux 通用），自动探测 → 未启动则拉起 → 打开浏览器。纯源码脚本，无第三方依赖。
3. **开始菜单（可选）**：Windows 用户可自行创建一个快捷方式指向 `python scripts/start_server.py` 固定到开始菜单（安装包不含快捷方式，需自己建）。

说明：WorkBuddy 侧边栏没有给插件的自定义按钮位，网页页签本身也不能启动本地进程，所以「点页面就自动起服务」只能通过上述三种能执行本地命令的入口实现。

## 使用

安装后，在 WorkBuddy 里问 Token 消耗 / 上下文占用 / 用量看板等问题，或说 `/context`，Skill 会自动触发。也可直接运行脚本：

```bash
SKILL_DIR="<本 skill 目录的绝对路径>"
DATA="$TEMP/ctx-insight-data.json"

python "$SKILL_DIR/scripts/collect.py" --out "$DATA"
python "$SKILL_DIR/scripts/render.py" --data "$DATA" --out "Context-Insight-看板.html" --scope all

# 或启动实时服务（默认 8765，被占自动顺延）
python "$SKILL_DIR/scripts/render.py" --serve --port 8765
```

Windows 用户把路径换成 `%USERPROFILE%` / `%TEMP%` 下的实际路径。

## 数据源

全部只读，来自本机 `~/.workbuddy/`：

- `workbuddy.db`：会话元数据、`session_usage`（最后快照）、会话积分；`projects/**/*.jsonl` 逐轮 `rawUsage.credit` 用于每日账单
- `projects/**/*.jsonl`：逐轮 usage（真实 Token）、压缩事件、技能 / 工具 / 命令调用、Agent 调用与完成摘要
- `audit-log/*.jsonl`：文件与命令安全事件
- `diagnostics/*.jsonl`：模型切换事件

## 能力边界

做不到（宿主未落盘，不编造）：逐元素精确计价的上下文细分、**任何现金金额 / 计费成本（全量核查无任何金额字段，账单显示 —）**、内容块级精确耗时、工具结果剪枝事件、单次请求组装明细（Context Browser）。积分是真实记录但不是账单金额。

详见 `context-insight/SKILL.md`。

## 打包

```bash
python "<skill-creator>/scripts/package_skill.py" . <输出目录>
```

产出 `context-insight.zip`，含 `SKILL.md` + `scripts/` + `assets/`。
