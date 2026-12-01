# -*- coding: utf-8 -*-
"""
context-insight 数据采集器
把 WorkBuddy 本地分散的用量/事件数据统一采集为一份 JSON。

数据源（全部只读）：
  1. workbuddy.db : sessions / session_usage / session_turn_interruptions
  2. audit-log/*.jsonl : 文件操作、命令执行、敏感保护等事件
  3. diagnostics/conversation-model-changes-*.jsonl : 模型切换事件

输出：JSON 到 stdout（默认）或 --out 指定文件。
"""
import argparse
import glob
import json
import os
import sqlite3
import sys
from datetime import datetime

def _local_tz():
    """使用运行机器的本地时区，避免把东八区写死导致其他地区用户时间错位。"""
    return datetime.now().astimezone().tzinfo

TZ = _local_tz()
WB_HOME = os.path.join(os.path.expanduser("~"), ".workbuddy")
DB_PATH = os.path.join(WB_HOME, "workbuddy.db")
AUDIT_DIR = os.path.join(WB_HOME, "audit-log")
DIAG_DIR = os.path.join(WB_HOME, "diagnostics")


def ts(ms):
    if not ms:
        return ""
    try:
        return datetime.fromtimestamp(int(ms) / 1000, TZ).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ""


def day(ms):
    s = ts(ms)
    return s[:10] if s else ""


def parse_json(s, default=None):
    if not s:
        return default if default is not None else {}
    try:
        return json.loads(s)
    except Exception:
        return default if default is not None else {}


def _safe_float(v):
    """把任意值安全转 float；非法/None/NaN 一律记作 0，避免单条坏数据毁掉整个采集。"""
    try:
        f = float(v)
        return f if f == f and abs(f) != float("inf") else 0.0
    except Exception:
        return 0.0


def json_for_script(obj):
    """序列化为可安全嵌入 <script> 的 JSON：把所有 < > & 转义为 unicode 转义序列。"""
    return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


# ---------- 1. 数据库 ----------
def collect_db():
    result = {"sessions": [], "interruptions": []}
    if not os.path.exists(DB_PATH):
        return result
    uri = "file:" + DB_PATH.replace("\\", "/") + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row

    try:
        rows = conn.execute("""
            SELECT s.*, u.used, u.size, u.updated_at AS usage_updated_at, u.credit_json
            FROM sessions s
            LEFT JOIN session_usage u ON u.session_id = s.id
            ORDER BY COALESCE(u.updated_at, s.updated_at) DESC
        """).fetchall()
    except Exception:
        # 兼容 session_usage 不存在的旧库
        rows = conn.execute("SELECT s.* FROM sessions s ORDER BY s.updated_at DESC").fetchall()

    for r in rows:
        d = dict(r)
        credits = parse_json(d.get("credit_json"), {})
        if not isinstance(credits, dict):
            credits = {}
        used = d.get("used") or 0
        size = d.get("size") or 0
        result["sessions"].append({
            "id": d.get("id"),
            "title": (d.get("title") or "（无标题会话）")[:120],
            "custom_title": d.get("custom_title") or "",
            "model": d.get("model") or "未知模型",
            "cwd": d.get("cwd") or "",
            "status": d.get("status") or "",
            "source_mode": d.get("source_mode") or "",
            "mode": d.get("mode") or "",
            "expert_id": d.get("expert_id") or "",
            "created": ts(d.get("created_at")),
            "created_day": day(d.get("created_at")),
            "updated": ts(d.get("usage_updated_at") or d.get("updated_at")),
            "updated_ms": d.get("usage_updated_at") or d.get("updated_at") or 0,
            "used": used,
            "size": size,
            "pct": round(used / size * 100, 1) if size else 0.0,
            "credit_total": round(sum(_safe_float(v) for v in credits.values()), 2),
            "credit_count": len(credits),
            # 逐次请求积分序列，作为「逐请求趋势」的近似信号
            "credits": [round(_safe_float(v), 2) for v in credits.values()],
            "context_window": d.get("context_window") or 0,
            "thought_level": d.get("thought_level") or "",
        })

    try:
        for r in conn.execute("SELECT * FROM session_turn_interruptions"):
            d = dict(r)
            result["interruptions"].append({
                "session_id": d.get("session_id"),
                "request_id": d.get("request_id"),
                "reason": d.get("reason_code") or "",
                "presentation": d.get("presentation") or "",
            })
    except Exception:
        pass

    conn.close()
    return result


# ---------- 2. 审计日志 ----------
def collect_audit():
    """按会话聚合文件/命令活动，支撑 File Activity 与 Context Events 卡片。"""
    sessions = {}
    all_events = []
    if not os.path.isdir(AUDIT_DIR):
        return {"by_session": sessions, "events": all_events}

    for path in sorted(glob.glob(os.path.join(AUDIT_DIR, "*.jsonl"))):
        if os.path.basename(path) == "manifest.jsonl":
            continue
        try:
            fh = open(path, encoding="utf-8", errors="replace")
        except Exception:
            continue
        with fh:
            for line in fh:
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                sid = o.get("sessionId") or ""
                etype = o.get("eventType") or ""
                category = o.get("category") or ""
                ts_ms = o.get("timestamp") or 0
                params = o.get("messageParams") or {}
                if not isinstance(params, dict):
                    params = {}

                event = {
                    "session_id": sid,
                    "request_id": o.get("requestId") or "",
                    "event_type": etype,
                    "category": category,
                    "decision": o.get("decision") or "",
                    "timestamp": ts_ms,
                    "time": ts(ts_ms),
                    "detail": "",
                }

                # 提取可读细节
                if etype.startswith("file-safety"):
                    p = params.get("path") or params.get("filePath") or params.get("target") or ""
                    event["detail"] = str(p)[:300]
                elif etype.startswith("command-safety"):
                    cmd = params.get("command") or params.get("commandPreview") or o.get("commandPreview") or ""
                    event["detail"] = str(cmd)[:300]
                elif "sensitive" in category:
                    event["detail"] = str(params.get("pattern") or params.get("reason") or "")[:200]

                all_events.append(event)
                if sid:
                    s = sessions.setdefault(sid, {"files": [], "commands": [], "events": 0})
                    s["events"] += 1
                    if etype.startswith("file-safety"):
                        s["files"].append({"time": event["time"], "detail": event["detail"], "type": etype})
                    elif etype.startswith("command-safety"):
                        s["commands"].append({"time": event["time"], "detail": event["detail"], "type": etype})

    # 限制每个会话列表长度，避免看板过大
    for s in sessions.values():
        s["files"] = s["files"][-200:]
        s["commands"] = s["commands"][-200:]
    all_events.sort(key=lambda e: e.get("timestamp") or 0)
    return {"by_session": sessions, "events": all_events[-3000:]}


# ---------- 3. 诊断日志（模型切换事件） ----------
def collect_diagnostics():
    events = []
    if not os.path.isdir(DIAG_DIR):
        return events
    for path in glob.glob(os.path.join(DIAG_DIR, "conversation-model-changes-*.jsonl")):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    try:
                        o = json.loads(line)
                    except Exception:
                        continue
                    events.append({
                        "session_id": o.get("conversationId") or "",
                        "old_model": o.get("oldModelId") or "",
                        "new_model": o.get("newModelId") or "",
                        "source": o.get("source") or "",
                        "reason": o.get("reason") or "",
                        "timestamp": o.get("occurredAt") or 0,
                        "time": ts(o.get("occurredAt")),
                        "kind": "model_switch",
                    })
        except Exception:
            continue
    events.sort(key=lambda e: e.get("timestamp") or 0)
    return events[-500:]


# ---------- 4b. 深度统计（Token 构成 / 真实事件计数 / 排行 / 会话卡片） ----------
# 九类上下文构成标签。system/tools 两项宿主未落盘、other 无独立记录，均如实记 0，不伪造数值。
# 注意：九类构成是按消息内容长度占比分摊真实 inputTokens 的**估算**，不是逐元素精确计价。
COMPOSE_LABELS = [
    ("system", "系统提示词"),
    ("tools", "工具定义"),
    ("user", "用户消息"),
    ("injected", "注入内容"),
    ("skill", "技能注入"),
    ("tool_result", "工具调用"),
    ("reply", "模型回复"),
    ("thinking", "模型思考"),
    ("other", "其他开销"),
]
# 【已移除耗时秒数分类】宿主只有事件时间戳，没有内容块级起止时间；
# 相邻事件间隔 ≠ 模型处理耗时，按它归因出「模型等待/等用户」是误导性假指标。
# 改为统计真实事件对的**次数**（见 ACTIVITY_LABELS），这个是真实可追溯的。
ACTIVITY_LABELS = [
    ("roundtrip", "模型往返/生成"),
    ("tool_exec", "工具执行"),
]


def _text_len(v):
    """粗略取内容长度，用于按内容占比分摊 token 分布（估算，非精确 tokenizer）。"""
    if v is None:
        return 0
    if isinstance(v, str):
        return len(v)
    if isinstance(v, list):
        total = 0
        for c in v:
            if isinstance(c, dict):
                total += len(str(c.get("text") or "")) + len(str(c.get("content") or ""))
            else:
                total += len(str(c))
        return total
    if isinstance(v, dict):
        return len(json.dumps(v, ensure_ascii=False))
    return len(str(v))


def _first_program(cmd):
    """
    从命令串里取真正的程序名，用于「命令执行」排行。

    关键：cd / export / source 等是「环境准备子命令」，必须**整段跳过**，
    否则会把 cd 的参数（目录路径末段，如 some-dir" / d）误当成程序名。
    """
    import re
    s = str(cmd or "").strip().replace("\r", " ").replace("\n", " ")
    if not s:
        return ""
    env_parts = {"cd", "pushd", "popd", "source", ".", "export", "set", "unset", "alias", "umask"}
    control = {"if", "then", "fi", "for", "do", "done", "while", "until",
               "case", "else", "elif", "esac", "function", "in"}
    # then / do / else 后面紧跟的就是真正要执行的命令，只剥掉关键字而非丢弃整段
    lead_control = {"then", "do", "else"}
    prefixes = {"sudo", "time", "command", "exec", "eval", "env", "nohup"}
    noise = {"try", "catch", "finally", "begin", "process", "end", "param"}
    for part in re.split(r"&&|;|\|\||\|", s):
        part = part.strip()
        if not part:
            continue
        # 可执行文件路径被引号整体包裹（路径里可能含空格）
        if part[0] in ('"', "'"):
            end = part.find(part[0], 1)
            toks = ([part[1:end]] + part[end + 1:].split()) if end > 0 else part.split()
        else:
            toks = part.split()
        if not toks:
            continue
        head = toks[0].strip('"\'').lower()
        # 环境准备 / 控制结构：整段都不是程序；then/do/else 只剥掉关键字
        if head in env_parts or head in control:
            if head not in lead_control:
                continue
            toks = toks[1:]
            if not toks:
                continue
        # 「$VAR = value」这种带空格的独立赋值语句也不是程序
        if len(toks) > 1 and toks[1] == "=" and re.match(r"^[A-Za-z_$][\w$]*$", toks[0]):
            continue
        for tok in toks:
            if re.match(r"^[A-Za-z_$][\w$]*=", tok):
                continue
            raw = tok.strip('"\'')
            if "/" in raw or "\\" in raw:
                raw = raw.replace("\\", "/").split("/")[-1]
            first = raw.strip('"\'').lower()
            if not first or first in prefixes or first in env_parts or first in control or first in noise:
                continue
            # PowerShell / 表达式噪声：$obj.Method()、[type]、&、多段 .NET 类型名等不是程序名
            if (not first.isascii() or re.search(r"[(){}\[\]&$;'\"]", first)
                    or (first.count(".") >= 2 and not first.endswith((".exe", ".cmd", ".bat", ".py", ".sh", ".js", ".ps1")))):
                continue
            return first[:40]
    return ""


def collect_deep_stats(session_ids):
    """
    一次遍历逐轮存档，产出截图所需的全部聚合：
      - 累计请求 token（input/output/cached/reasoning）
      - 九类上下文构成（按内容长度占比分摊的估算；未落盘/无记录项标 0 并在看板说明）
      - 真实事件计数（function_call_result→下一轮 的往返次数、function_call→result 的工具执行次数）
      - 技能加载、工具调用、命令执行排行
      - 轮次（conversationRequestId 去重）、步数（function_call 数）、最后消息、模型序列
    """
    out = {}
    if not os.path.isdir(PROJECTS_DIR):
        return out
    want = session_ids if session_ids else None

    for path in glob.glob(os.path.join(PROJECTS_DIR, "**", "*.jsonl"), recursive=True):
        sid = os.path.splitext(os.path.basename(path))[0]
        if want is not None and sid not in want:
            continue
        st = out.setdefault(sid, {
            "input": 0, "output": 0, "cached": 0, "reasoning": 0, "requests": 0,
            "turns": 0, "steps": 0, "compacts": 0,
            "req_ids": set(), "skills": {}, "tools": {}, "programs": {},
            "compose_chars": dict.fromkeys([k for k, _ in COMPOSE_LABELS], 0),
            "activity": dict.fromkeys([k for k, _ in ACTIVITY_LABELS], 0),
            "last_message": "", "last_message_time": "", "first_ts": 0, "last_ts": 0,
            "models": [], "cwd": "", "title": "", "events": [],
        })
        try:
            fh = open(path, encoding="utf-8", errors="replace")
        except Exception:
            continue
        with fh:
            for line in fh:
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                t = o.get("type") or ""
                ts_ms = o.get("timestamp") or 0
                pd = o.get("providerData") or {}
                if not isinstance(pd, dict):
                    pd = {}
                if ts_ms:
                    if not st["first_ts"] or ts_ms < st["first_ts"]:
                        st["first_ts"] = ts_ms
                    if ts_ms > st["last_ts"]:
                        st["last_ts"] = ts_ms
                if o.get("cwd") and not st["cwd"]:
                    st["cwd"] = str(o["cwd"])

                # 记录事件用于真实事件对计数（不是耗时秒数）
                if ts_ms and t in ("function_call", "function_call_result", "reasoning", "message"):
                    st["events"].append((ts_ms, t, o.get("role") or ""))

                # 轮次：按 conversationRequestId 去重
                rid = pd.get("conversationRequestId") or ""
                if rid:
                    st["req_ids"].add(rid)
                # 用户消息也算一轮
                if t == "message" and o.get("role") == "user":
                    st["turns"] += 1

                # 模型序列（切换检测）
                model = pd.get("model") or ""
                if model and (not st["models"] or st["models"][-1]["model"] != model):
                    st["models"].append({"model": model, "time": ts(ts_ms)})

                # 标题
                if t == "ai-title" and o.get("aiTitle") and not st["title"]:
                    st["title"] = str(o["aiTitle"])[:120]

                # 内容分类（按字符数占比分摊）
                chars = 0
                key = None
                if t == "message":
                    c = o.get("content")
                    s = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
                    chars = _text_len(c)
                    if "system-reminder" in s[:600]:
                        key = "injected"
                    elif o.get("role") == "user":
                        key = "user"
                    else:
                        key = "reply"
                    # 最后消息
                    if o.get("role") in ("user", "assistant"):
                        txt = s if isinstance(s, str) else ""
                        if isinstance(c, list):
                            parts = []
                            for it in c:
                                if isinstance(it, dict) and it.get("type") in ("text", "input_text", "output_text"):
                                    parts.append(str(it.get("text") or ""))
                            txt = " ".join(parts) if parts else txt
                        txt = " ".join(str(txt).split())[:300]
                        if txt:
                            st["last_message"] = txt
                            st["last_message_time"] = ts(ts_ms)
                elif t == "reasoning":
                    chars = _text_len(o.get("content") or o.get("rawContent"))
                    key = "thinking"
                elif t == "function_call":
                    st["steps"] += 1
                    chars = _text_len(o.get("arguments"))
                    key = "tool_result"
                    n = o.get("name") or "?"
                    st["tools"][n] = st["tools"].get(n, 0) + 1
                    args = o.get("arguments")
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except Exception:
                            args = {}
                    if not isinstance(args, dict):
                        args = {}
                    # 技能加载：既计数，也把技能参数归入「技能注入」类（不再全塞进工具调用）
                    is_skill = str(n).lower() in ("skill", "useskill", "loadskill") or bool(args.get("skill"))
                    if is_skill:
                        sk = str(args.get("skill") or args.get("name") or "unknown")
                        st["skills"][sk] = st["skills"].get(sk, 0) + 1
                        key = "skill"
                    # 命令执行排行
                    cmd = args.get("command") or args.get("cmd") or ""
                    if cmd and str(n).lower() in ("bash", "powershell", "shell", "execute_command", "run_code"):
                        prog = _first_program(cmd) or str(n)
                        st["programs"][prog] = st["programs"].get(prog, 0) + 1
                elif t == "function_call_result":
                    chars = _text_len(o.get("output"))
                    key = "tool_result"
                if key:
                    st["compose_chars"][key] = st["compose_chars"].get(key, 0) + chars

                # 逐轮 usage 累计
                usage = pd.get("usage") or {}
                if not isinstance(usage, dict):
                    usage = {}
                if usage and t in ("function_call", "message"):
                    st["input"] += int(_safe_float(usage.get("inputTokens")))
                    st["output"] += int(_safe_float(usage.get("outputTokens")))
                    st["requests"] += int(_safe_float(usage.get("requests")) or 0)
                    for d in (usage.get("inputTokensDetails") or []):
                        if isinstance(d, dict):
                            st["cached"] += int(_safe_float(d.get("cached_tokens")))
                    for d in (usage.get("outputTokensDetails") or []):
                        if isinstance(d, dict):
                            st["reasoning"] += int(_safe_float(d.get("reasoning_tokens")))
                # 压缩事件
                if pd.get("compactionId") or pd.get("isCompacted"):
                    st["compacts"] += 1

        # 真实事件对计数（不是耗时）：只数「确实发生了」的事件转移，与间隔长短无关。
        # 工具执行：function_call → function_call_result
        # 模型往返：function_call_result → reasoning / function_call
        evs = sorted(st["events"], key=lambda x: x[0])
        for (t1, typ1, _), (t2, typ2, role2) in zip(evs, evs[1:]):
            if typ1 == "function_call" and typ2 == "function_call_result":
                st["activity"]["tool_exec"] += 1
            elif typ1 == "function_call_result":
                # 工具结果之后：reasoning / 下一次 function_call / assistant 直接回复，
                # 都是真实的一次模型往返（原始数据中 assistant 回复占多数）。
                # message/user 是用户发言，不是模型生成，不计入。
                if typ2 in ("reasoning", "function_call") or (typ2 == "message" and role2 != "user"):
                    st["activity"]["roundtrip"] += 1
        st["events"] = []  # 不进 payload

    # 收敛为可序列化结构
    result = {}
    for sid, st in out.items():
        total_req = st["input"] + st["output"]
        # 按内容占比分摊「输入侧」token，输出侧按真实 reasoning/reply 拆
        chars = st["compose_chars"]
        # 输出类用真实 token 覆盖估算
        reply_tok = max(0, st["output"] - st["reasoning"])
        comp = {}
        in_keys = ["system", "tools", "user", "injected", "skill", "tool_result", "other"]
        char_sum = sum(chars.get(k, 0) for k in in_keys) or 1
        for k in in_keys:
            comp[k] = int(round(st["input"] * chars.get(k, 0) / char_sum))
        comp["reply"] = reply_tok
        comp["thinking"] = st["reasoning"]
        # 四舍五入残差只归入「有真实可归因数据」的类别，保证九类之和严格等于累计 Token。
        # 绝不塞进 system/tools/other：它们宿主未落盘/无独立记录，必须保持 0。
        residual = total_req - sum(comp.values())
        if residual:
            real_keys = ["user", "injected", "skill", "tool_result", "reply", "thinking"]
            target = max(real_keys, key=lambda k: comp.get(k, 0))
            comp[target] = max(0, comp[target] + residual)
        # system / tools 宿主未落盘；other 在本地存档中没有独立可归因的输入记录，
        # 两者均如实保持 0，由看板分别标注「未落盘」与「无独立记录」，绝不按比例编造。
        result[sid] = {
            "input": st["input"], "output": st["output"], "cached": st["cached"],
            "reasoning": st["reasoning"], "requests": st["requests"],
            "turns": len(st["req_ids"]) or st["turns"], "steps": st["steps"],
            "compacts": st["compacts"], "total_tokens": total_req,
            "compose": comp, "compose_chars": chars,
            "activity": {k: int(v) for k, v in st["activity"].items()},
            "skills": dict(sorted(st["skills"].items(), key=lambda x: -x[1])[:20]),
            "tools": dict(sorted(st["tools"].items(), key=lambda x: -x[1])[:40]),
            "programs": dict(sorted(st["programs"].items(), key=lambda x: -x[1])[:20]),
            "last_message": st["last_message"], "last_message_time": st["last_message_time"],
            "first_ts": st["first_ts"], "last_ts": st["last_ts"],
            "models": st["models"][-30:], "cwd": st["cwd"], "ai_title": st["title"],
        }
    return result


# ---------- 4. 逐轮对话存档（核心升级：对标 dsh-context 的逐请求数据） ----------
PROJECTS_DIR = os.path.join(WB_HOME, "projects")


def collect_session_turns(session_ids):
    """
    读 ~/.workbuddy/projects/**/*.jsonl，提取每条会话的逐轮 usage 明细、token 拆分、
    压缩事件、请求抬头文本。这是 dsh-context 逐请求趋势与事件时间线的数据基础。
    """
    turns = {}       # session_id -> [turn, ...]
    meta = {}        # session_id -> {first_ts,last_ts,models}
    if not os.path.isdir(PROJECTS_DIR):
        return {"turns": turns, "meta": meta}

    want = session_ids if session_ids else None
    for path in glob.glob(os.path.join(PROJECTS_DIR, "**", "*.jsonl"), recursive=True):
        sid = os.path.splitext(os.path.basename(path))[0]
        if want is not None and sid not in want:
            continue
        arr = turns.setdefault(sid, [])
        m = meta.setdefault(sid, {"first_ts": 0, "last_ts": 0, "models": set()})
        try:
            fh = open(path, encoding="utf-8", errors="replace")
        except Exception:
            continue
        with fh:
            for line in fh:
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                t = o.get("type") or ""
                ts_ms = o.get("timestamp") or 0
                if ts_ms:
                    if not m["first_ts"] or ts_ms < m["first_ts"]:
                        m["first_ts"] = ts_ms
                    if ts_ms > m["last_ts"]:
                        m["last_ts"] = ts_ms

                pd = o.get("providerData") or {}
                if not isinstance(pd, dict):
                    pd = {}
                model = pd.get("model") or ""

                # 模型切换（逐轮级，比 diagnostics 更细）
                if model and model not in m["models"]:
                    m["models"].add(model)

                usage = pd.get("usage") or {}
                if not isinstance(usage, dict):
                    usage = {}

                # 压缩事件
                if pd.get("compactionId") or pd.get("isCompacted"):
                    arr.append({
                        "kind": "compact",
                        "ts": ts_ms,
                        "time": ts(ts_ms),
                        "model": model,
                        "compact_type": pd.get("compactType") or "",
                        "trigger": pd.get("compactionTrigger") or "",
                        "context_tokens": pd.get("contextTokens") or 0,
                        "agent": pd.get("agent") or "",
                        "agent_id": pd.get("agentId") or "",
                    })

                # 逐轮 usage（function_call 与 message 两类带 usage）
                if usage and t in ("function_call", "message"):
                    inp = _safe_float(usage.get("inputTokens"))
                    out = _safe_float(usage.get("outputTokens"))
                    total = _safe_float(usage.get("totalTokens")) or (inp + out)
                    # token 拆分
                    cached = 0
                    reasoning = 0
                    for d in (usage.get("inputTokensDetails") or []):
                        if isinstance(d, dict):
                            cached += _safe_float(d.get("cached_tokens"))
                    for d in (usage.get("outputTokensDetails") or []):
                        if isinstance(d, dict):
                            reasoning += _safe_float(d.get("reasoning_tokens"))

                    # 抬头文本：用户说了什么 / 助手回了什么
                    brief = ""
                    msg = o.get("message") or {}
                    if isinstance(msg, dict):
                        content = msg.get("content") or ""
                        if isinstance(content, list):
                            parts = []
                            for c in content:
                                if isinstance(c, dict) and c.get("type") == "text":
                                    parts.append(str(c.get("text") or ""))
                            content = " ".join(parts)
                        brief = str(content)[:200]
                    if not brief:
                        brief = str(o.get("content") or "")[:200]

                    arr.append({
                        "kind": "turn",
                        "ts": ts_ms,
                        "time": ts(ts_ms),
                        "type": t,
                        "model": model,
                        "requests": int(_safe_float(usage.get("requests")) or 0),
                        "input": int(inp),
                        "output": int(out),
                        "total": int(total),
                        "cached": int(cached),
                        "reasoning": int(reasoning),
                        "brief": brief,
                        "agent_id": pd.get("agentId") or "",
                        "tool_calls": o.get("toolCalls") or [],
                    })

    # 排序 + 裁剪（防止看板过大），保留最近 600 轮
    for sid, arr in turns.items():
        arr.sort(key=lambda x: x.get("ts") or 0)
        turns[sid] = arr[-600:]
        meta[sid]["models"] = sorted(meta[sid]["models"])
    return {"turns": turns, "meta": meta}


def current_session_id():
    """当前会话 id：取宿主真实环境变量，而不是用「最近更新」臆测。"""
    for key in ("CODEBUDDY_SESSION_ID", "CLAUDE_SESSION_ID"):
        v = os.environ.get(key)
        if v:
            return v
    return ""


def collect_all():
    """完整采集一次，返回 payload。render.py 的实时服务也复用此入口，保证口径一致。"""
    db = collect_db()
    audit = collect_audit()
    model_events = collect_diagnostics()

    # 逐轮数据：只采集 db 中登记的会话，避免无关存档
    known_ids = {s["id"] for s in db["sessions"]}
    turns_data = collect_session_turns(known_ids)
    deep = collect_deep_stats(known_ids)

    return {
        "generated": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "db_path": DB_PATH,
        "current_session_id": current_session_id(),
        "sessions": db["sessions"],
        "interruptions": db["interruptions"],
        "audit_by_session": audit["by_session"],
        "audit_events": audit["events"],
        "model_events": model_events,
        "turns": turns_data["turns"],
        "turn_meta": turns_data["meta"],
        "deep": deep,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", help="输出 JSON 文件路径；不指定则输出到 stdout")
    args = ap.parse_args()

    payload = collect_all()
    text = json_for_script(payload)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print("collected ->", args.out, file=sys.stderr)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
