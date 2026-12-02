# Context Insight v1.1.2 · 上架操作手册

两个目标：**WorkBuddy 技能市场** + **GitHub 公开仓库**。本文件是操作清单，`context-insight.zip` 与 `context-insight-repo/` 均已备好。

---

## 一、技能说明书在哪（回答你的问题）

有，而且很完整，共两层：

| 文件 | 作用 |
|---|---|
| `context-insight/SKILL.md` | **技能说明书本体**：能力、数据源、口径边界、Quick Start、三种打开入口、常见问题、Resources。上架后平台/用户读的就是它。 |
| `提审清单_Context-Insight.md`（本文件） | **上架操作手册**：平台字段、文案、GitHub 步骤。 |
| `context-insight-repo/README.md` | GitHub 仓库首页展示文档。 |

`SKILL.md` frontmatter 已含上架必需字段：`name` / `version: 1.1.2` / `author: 德哥聊AI` / `display_name` / `display_name_en` / `description` / `description_zh` / `description_en`。

---

## 二、上架 WorkBuddy 技能市场

### 前置条件（需你本人操作，我无法代劳）
- [ ] 登录 WorkBuddy 开放平台，完成开发者认证（个人实名 / 企业认证）。入口以官网实际为准（workbuddy.cn → 开放平台）。
- [ ] 认证通过后补齐开发者资料：头像 512×512、昵称全平台唯一、简介、联系方式——不补齐发布入口不解锁。
- [ ] 进入「发布管理 → 技能 → 创建」，上传 `context-insight.zip`（36 KB，远小于 3 MB 上限）。

### 平台字段核对（上传自动读取 frontmatter）
| 字段 | 值 | 状态 |
|---|---|---|
| name | `context-insight` | ✅ kebab-case |
| version | `1.1.2` | ✅ SemVer 三段式 |
| author | 德哥聊AI | ✅ |
| display_name | Context Insight · WorkBuddy 上下文洞察 | ✅ |
| display_name_en | Context Insight - WorkBuddy Context Observer | ✅ |
| description_zh / en | 见 SKILL.md | ✅ |

### 平台 UI 手填项
| 项目 | 建议值 |
|---|---|
| 展示分类 | 效率工具 / 开发者工具（按平台实际选项） |
| 头像 | `context-insight-avatar.png`（512×512，4.7 KB，已生成） |
| 服务类目 | 效率工具、数据分析、开发运维（按平台可选项） |

### 审核与发布
- 提交后走安全扫描 + AI 审核 + 人工抽检，官方口径 7 个工作日内（实测有隔夜通过的）。
- **审核期间不要再改文件重新上传**，可能打断流程。
- 审核通过后状态为「待发布」，需你手动点「发布」才公开。
- 上架后是否收费：付费方式一旦确定不可改，免费不能直接转付费；建议先免费上架。

### 市场文案（可直接复制）
**一句话介绍**：把 WorkBuddy 的 Token 消耗、上下文占用和会话活动做成可视化看板，多种排序一眼看透用量分布。

**详细描述**：
Context Insight 读取你本机 WorkBuddy 的逐轮用量记录，生成可视化看板：
- 累计 Token、逐轮请求、压缩事件等核心指标
- 九类上下文构成、项目 / 技能 / 工具 / 命令排行
- DSH 式主界面：六宫格 KPI、日期范围切换、活跃度热力图、Token 统计、真实事件计数、四个排行
- 卡片式会话列表：搜索会话 / 分组、归档筛选、最近更新 / Token 总用量 / 当前上下文排序、按分组展示
- 点击会话卡片进入详情页：上下文统计、时间线、命令执行、Agent 编队
- 离线单文件快照，或本机实时服务（打开 / 切回自动刷新）

严格区分真实数据与估算：数字来自本地逐轮存档；系统提示词、工具定义等宿主未落盘项如实标注；账单分积分（逐轮 `rawUsage.credit` 真实归日）与现金（宿主无任何金额字段，显示 —），不编造金额；精确耗时等做不到的指标不编造。

**示例提问**：
- 打开看板
- 用 context-insight 看看我哪个会话最烧 Token
- 生成我的 WorkBuddy 用量看板
- 我的上下文被什么占用了？
- 列出我最近用得最多的工具和技能

---

## 三、上架 GitHub（重点：为什么连接器不行，你需要做什么）

### 现状（已实测确认，非猜测）
- GitHub 连接器**已连接、账号可读**：`get_me` 返回 `TonnySun`（public_repos=1）。
- 但建仓 `create_repository` 返回 **`403 Resource not accessible by integration`**。
- 原因：WorkBuddy 内置 GitHub 连接器是 **GitHub App 集成身份，权限被限制为只读**。create_repository / push_files 等所有写操作都会 403。
- **关键结论：这不是授权没勾对，重连也没用，你无法在这个 connector 上加建仓权限。** 多个独立来源一致确认。

### 你需要做的（一次性，约 3 分钟）
1. 打开 https://github.com/settings/tokens → **Generate new token (classic)**。
2. Note 填 `workbuddy-context-insight-publish`；Expiration 选短一点（如 30 天）。
3. 勾选 **`repo`** 这一组（完整仓库读写权限）即可。
4. 生成后复制 token（只显示一次，形如 `ghp_...`）。

### 然后我来执行
你把 token 设置成环境变量后告诉我，我运行仓库里已备好的 `上传GitHub.py`，它会自动：
验 token → 建公开仓库 `Context-Insight-Workbuddy` → git init/add/commit → 一次性内联 URL 推送（**token 不写入任何文件**）→ 核验远程分支。

- PowerShell：`$env:GH_TOKEN="ghp_xxx"; python 上传GitHub.py`
- 或你把 token 发给我，我在这边临时设置并执行（用完即清）。

> 安全提示：推送成功后可到 GitHub 后台删除该 PAT。脚本不会把 token 写进 `.git/config` 或任何文件。

### 如果你更想自己 push（不给我 token）
在 `context-insight-repo/` 里打开 PowerShell：
```powershell
git init
git add -A
git commit -m "Release v1.1.2"
git remote add origin https://github.com/TonnySun/Context-Insight-Workbuddy.git
git branch -M main
git push -u origin main
```
前提：先在 https://github.com/new 手动建公开空仓库（**不要勾 README / .gitignore / LICENSE**），并确保本机 Git 凭据管理器里已存 GitHub token。

---

## 三点五、审核不通过怎么办（重要）

**首要嫌疑：旧包里的 `.bat`。** 你之前提交的版本含 `启动看板.bat`。查证到的 SkillHub 发布规范明确「禁止 .bat 文件：可执行脚本会被拒绝，需改名为 .txt」；腾讯云官方证实 SkillHub 三线安全审核重点查「命令执行风险」。

**已修复**：现用包已移除 .bat，换成跨平台纯源码脚本 `scripts/start_server.py`（.py 可读源码，审核通常接受），功能等价（探测→拉起→开浏览器）。请用新包重提。

**其它可能原因**（需你提供审核反馈原文确诊）：
- frontmatter 字段：第三方工作流称 SkillHub 要 `slug`/`displayName`，本包用 WorkBuddy 标准 `name`/`display_name`。因权威度不足未盲改，若重提报字段错，按报错补。
- zip 结构：提审用带一层 `context-insight/` 的标准包；若平台要求 SKILL.md 在根目录，改用免解压版。
- 命令执行/网络：脚本会起本地服务、绑 127.0.0.1；提交说明里强调「仅本机回环、只读本地、不联网外传」。

## 四、合规自检（已完成）
- [x] 不联网、不上传用户数据：采集只读本地文件
- [x] 无硬编码个人信息、无绝对路径
- [x] 数据口径诚实：耗时统计已移除、现金标不可得（账单显示 —）、积分标真实非账单、构成标估算
- [x] **包内 5 文件：`SKILL.md` + `scripts/`(3: collect/render/start_server) + `assets/`(1)，无 .bat、无运行态残留**
- [x] zip 37 KB < 3 MB
- [x] 只用 Python 标准库，无第三方依赖

## 五、已知限制（如实披露）
- 只在 WorkBuddy 环境有意义：读的是 WorkBuddy 自身本地数据目录（换宿主需改采集器）
- 侧边栏无法放自定义固定按钮（产品能力限制），入口走结果区网页页签 / 启动器 / 开始菜单
- 精确逐元素上下文计价、现金金额、内容块级耗时：宿主未落盘（全量核查无金额字段），做不到，已标注；积分来自真实逐轮记录并在账单中单独展示
