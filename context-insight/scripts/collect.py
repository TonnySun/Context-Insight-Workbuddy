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
import copy
import glob
import json
import os
import sqlite3
import sys
import time
from datetime import datetime

# ---- 局部采集缓存：按文件指纹 (mtime_ns, size) 复用未变化的会话解析结果 ----
# 每个会话一个独立 jsonl；只有 mtime/size 变化才重读，未变化直接复用上次结果。
# 进程内缓存，服务常驻时跨请求复用；离线模式每次新进程自然为空、全量采集。
_JOURNAL_CACHE = {"deep": {}, "turns": {}, "agents": {}, "bill": {}}
_COLLECT_STATS = {"reread": 0, "reused": 0, "new": 0, "removed": 0}


def _file_fingerprint(path):
    """文件指纹：mtime_ns + size。内容不变则指纹不变，可用于判断是否需要重读。"""
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _reset_collect_stats():
    global _COLLECT_STATS
    _COLLECT_STATS = {"reread": 0, "reused": 0, "new": 0, "removed": 0}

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


def current_user_id(conn):
    """判定当前账号 user_id，用于过滤混入本地库的其他账号会话。

    优先级：
      1. 环境变量 CODEBUDDY_SESSION_ID 对应的会话 user_id（最准）
      2. 最新更新的会话 user_id（无环境变量时兜底）
    取不到返回空字符串，此时不过滤（保持旧行为，避免误删数据）。
    """
    sid = os.environ.get("CODEBUDDY_SESSION_ID", "").strip()
    if sid:
        try:
            r = conn.execute("SELECT user_id FROM sessions WHERE id=?", (sid,)).fetchone()
            if r and r["user_id"]:
                return r["user_id"]
        except Exception:
            pass
    try:
        r = conn.execute("SELECT user_id FROM sessions WHERE user_id IS NOT NULL "
                         "ORDER BY updated_at DESC LIMIT 1").fetchone()
        if r:
            return r["user_id"]
    except Exception:
        pass
    return ""


def space_groups(conn, uid):
    """返回 {space_id: space_name} 与 {session_id: group_name}。

    WorkBuddy 的分组就是「空间」：sessions.space_id → spaces.name。
    group_title/group_id 目前在宿主全部为空，不能作为分组来源。
    只取当前账号的空间；无空间或 space_id=-1 的会话归入「默认分组」。
    """
    names = {}
    if uid:
        try:
            for r in conn.execute("SELECT id, name FROM spaces "
                                  "WHERE deleted_at=-1 AND user_id=?", (uid,)):
                names[r["id"]] = r["name"]
        except Exception:
            pass
    return names


# ---------- 1. 数据库 ----------
def collect_db():
    result = {"sessions": [], "interruptions": []}
    if not os.path.exists(DB_PATH):
        return result
    uri = "file:" + DB_PATH.replace("\\", "/") + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row

    uid = current_user_id(conn)
    names = space_groups(conn, uid)
    result["current_user_id"] = uid
    result["spaces"] = [{"id": k, "name": v} for k, v in sorted(names.items(),
                                                                key=lambda x: x[1])]

    try:
        rows = conn.execute("""
            SELECT s.*, u.used, u.size, u.updated_at AS usage_updated_at, u.credit_json
            FROM sessions s
            LEFT JOIN session_usage u ON u.session_id = s.id
            WHERE (? = '' OR s.user_id = ?)
            ORDER BY COALESCE(u.updated_at, s.updated_at) DESC
        """, (uid, uid)).fetchall()
    except Exception:
        # 兼容 session_usage 不存在的旧库
        rows = conn.execute("SELECT s.* FROM sessions s "
                            "WHERE (? = '' OR user_id = ?) "
                            "ORDER BY updated_at DESC", (uid, uid)).fetchall()

    for r in rows:
        d = dict(r)
        # 真实分组：WorkBuddy 的「分组」就是空间；group_title/group_id 宿主目前全空
        sid_raw = d.get("space_id")
        group = names.get(sid_raw, "默认分组") if sid_raw and sid_raw != -1 else "默认分组"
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
            # WorkBuddy 没有「工作区」概念，界面的分组来自空间：space_id → spaces.name
            "group_id": str(sid_raw) if sid_raw and sid_raw != -1 else "",
            "group_title": group,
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


def _blank_st():
    """一个空的文件级聚合结构（含 set，仅进程内使用，不进 payload）。"""
    return {
        "input": 0, "output": 0, "cached": 0, "reasoning": 0, "requests": 0,
        "turns": 0, "steps": 0, "compacts": 0,
        "req_ids": set(), "skills": {}, "tools": {}, "programs": {},
        "compose_chars": dict.fromkeys([k for k, _ in COMPOSE_LABELS], 0),
        "activity": dict.fromkeys([k for k, _ in ACTIVITY_LABELS], 0),
        "last_message": "", "last_message_time": "", "first_ts": 0, "last_ts": 0,
        "models": [], "cwd": "", "title": "", "events": [],
    }


def _merge_st(dst, src):
    """把单文件解析结果 src 合并进会话级 dst（同一会话可能有多个 jsonl 存档）。"""
    for k in ("input", "output", "cached", "reasoning", "requests", "turns", "steps", "compacts"):
        dst[k] += src.get(k, 0)
    dst["req_ids"].update(src.get("req_ids", set()))
    for k in ("skills", "tools", "programs", "compose_chars", "activity"):
        target = dst[k]
        for name, v in (src.get(k) or {}).items():
            target[name] = target.get(name, 0) + v
    dst["events"].extend(src.get("events", []))
    for k in ("first_ts", "last_ts"):
        v = src.get(k, 0)
        if v and (not dst[k] or (k == "first_ts" and v < dst[k]) or (k == "last_ts" and v > dst[k])):
            dst[k] = v
    if src.get("cwd") and not dst["cwd"]:
        dst["cwd"] = src["cwd"]
    if src.get("title") and not dst["title"]:
        dst["title"] = src["title"]
    if src.get("last_message_time") and src["last_message_time"] >= dst["last_message_time"]:
        dst["last_message"] = src["last_message"]
        dst["last_message_time"] = src["last_message_time"]
    # 模型序列按时间顺序去重合并
    seen_models = {m["model"] for m in dst["models"]}
    for m in src.get("models", []):
        if m["model"] not in seen_models:
            dst["models"].append(m)
            seen_models.add(m["model"])
    dst["models"].sort(key=lambda m: m.get("time", ""))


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

    paths = [p for p in glob.glob(os.path.join(PROJECTS_DIR, "**", "*.jsonl"), recursive=True)]
    seen_paths = set()
    for path in paths:
        sid = os.path.splitext(os.path.basename(path))[0]
        if want is not None and sid not in want:
            continue
        seen_paths.add(path)
        fp = _file_fingerprint(path)
        cached = _JOURNAL_CACHE["deep"].get(path)
        if cached and cached["fp"] == fp and fp is not None:
            # 指纹未变：复用该文件上次的原始解析结果（深拷贝，避免累加污染缓存）
            file_st = copy.deepcopy(cached["raw"])
            _merge_st(out.setdefault(sid, _blank_st()), file_st)
            _COLLECT_STATS["reused"] += 1
            continue
        _COLLECT_STATS["new" if cached is None else "reread"] += 1
        file_st = _blank_st()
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
                    if not file_st["first_ts"] or ts_ms < file_st["first_ts"]:
                        file_st["first_ts"] = ts_ms
                    if ts_ms > file_st["last_ts"]:
                        file_st["last_ts"] = ts_ms
                if o.get("cwd") and not file_st["cwd"]:
                    file_st["cwd"] = str(o["cwd"])

                # 记录事件用于真实事件对计数（不是耗时秒数）
                if ts_ms and t in ("function_call", "function_call_result", "reasoning", "message"):
                    file_st["events"].append((ts_ms, t, o.get("role") or ""))

                # 轮次：按 conversationRequestId 去重
                rid = pd.get("conversationRequestId") or ""
                if rid:
                    file_st["req_ids"].add(rid)
                # 用户消息也算一轮
                if t == "message" and o.get("role") == "user":
                    file_st["turns"] += 1

                # 模型序列（切换检测）
                model = pd.get("model") or ""
                if model and (not file_st["models"] or file_st["models"][-1]["model"] != model):
                    file_st["models"].append({"model": model, "time": ts(ts_ms)})

                # 标题
                if t == "ai-title" and o.get("aiTitle") and not file_st["title"]:
                    file_st["title"] = str(o["aiTitle"])[:120]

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
                            file_st["last_message"] = txt
                            file_st["last_message_time"] = ts(ts_ms)
                elif t == "reasoning":
                    chars = _text_len(o.get("content") or o.get("rawContent"))
                    key = "thinking"
                elif t == "function_call":
                    file_st["steps"] += 1
                    chars = _text_len(o.get("arguments"))
                    key = "tool_result"
                    n = o.get("name") or "?"
                    file_st["tools"][n] = file_st["tools"].get(n, 0) + 1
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
                        file_st["skills"][sk] = file_st["skills"].get(sk, 0) + 1
                        key = "skill"
                    # 命令执行排行
                    cmd = args.get("command") or args.get("cmd") or ""
                    if cmd and str(n).lower() in ("bash", "powershell", "shell", "execute_command", "run_code"):
                        prog = _first_program(cmd) or str(n)
                        file_st["programs"][prog] = file_st["programs"].get(prog, 0) + 1
                elif t == "function_call_result":
                    chars = _text_len(o.get("output"))
                    key = "tool_result"
                if key:
                    file_st["compose_chars"][key] = file_st["compose_chars"].get(key, 0) + chars

                # 逐轮 usage 累计
                usage = pd.get("usage") or {}
                if not isinstance(usage, dict):
                    usage = {}
                if usage and t in ("function_call", "message"):
                    file_st["input"] += int(_safe_float(usage.get("inputTokens")))
                    file_st["output"] += int(_safe_float(usage.get("outputTokens")))
                    file_st["requests"] += int(_safe_float(usage.get("requests")) or 0)
                    for d in (usage.get("inputTokensDetails") or []):
                        if isinstance(d, dict):
                            file_st["cached"] += int(_safe_float(d.get("cached_tokens")))
                    for d in (usage.get("outputTokensDetails") or []):
                        if isinstance(d, dict):
                            file_st["reasoning"] += int(_safe_float(d.get("reasoning_tokens")))
                # 压缩事件
                if pd.get("compactionId") or pd.get("isCompacted"):
                    file_st["compacts"] += 1

        # 真实事件对计数（不是耗时）：只数「确实发生了」的事件转移，与间隔长短无关。
        # 工具执行：function_call → function_call_result
        # 模型往返：function_call_result → reasoning / function_call
        evs = sorted(file_st["events"], key=lambda x: x[0])
        for (t1, typ1, _), (t2, typ2, role2) in zip(evs, evs[1:]):
            if typ1 == "function_call" and typ2 == "function_call_result":
                file_st["activity"]["tool_exec"] += 1
            elif typ1 == "function_call_result":
                # 工具结果之后：reasoning / 下一次 function_call / assistant 直接回复，
                # 都是真实的一次模型往返（原始数据中 assistant 回复占多数）。
                # message/user 是用户发言，不是模型生成，不计入。
                if typ2 in ("reasoning", "function_call") or (typ2 == "message" and role2 != "user"):
                    file_st["activity"]["roundtrip"] += 1
        file_st["events"] = []  # 不进 payload
        _merge_st(out.setdefault(sid, _blank_st()), file_st)
        _JOURNAL_CACHE["deep"][path] = {"fp": fp, "raw": copy.deepcopy(file_st)}

    # 清掉已不存在的会话文件缓存
    if want is not None:
        for p in list(_JOURNAL_CACHE["deep"].keys()):
            if p not in seen_paths:
                del _JOURNAL_CACHE["deep"][p]
                _COLLECT_STATS["removed"] += 1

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
    seen_tp = set()
    for path in glob.glob(os.path.join(PROJECTS_DIR, "**", "*.jsonl"), recursive=True):
        sid = os.path.splitext(os.path.basename(path))[0]
        if want is not None and sid not in want:
            continue
        seen_tp.add(path)
        fp = _file_fingerprint(path)
        cached = _JOURNAL_CACHE["turns"].get(path)
        if cached and cached["fp"] == fp and fp is not None:
            file_arr = list(cached["arr"])
            file_m = {"first_ts": cached["meta"]["first_ts"], "last_ts": cached["meta"]["last_ts"], "models": set(cached["meta"]["models"])}
        else:
            file_arr = []
            file_m = {"first_ts": 0, "last_ts": 0, "models": set()}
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
                        if not file_m["first_ts"] or ts_ms < file_m["first_ts"]:
                            file_m["first_ts"] = ts_ms
                        if ts_ms > file_m["last_ts"]:
                            file_m["last_ts"] = ts_ms

                    pd = o.get("providerData") or {}
                    if not isinstance(pd, dict):
                        pd = {}
                    model = pd.get("model") or ""

                    # 模型切换（逐轮级，比 diagnostics 更细）
                    if model and model not in file_m["models"]:
                        file_m["models"].add(model)

                    usage = pd.get("usage") or {}
                    if not isinstance(usage, dict):
                        usage = {}

                    # 压缩事件
                    if pd.get("compactionId") or pd.get("isCompacted"):
                        file_arr.append({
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

                        file_arr.append({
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
        turns.setdefault(sid, []).extend(file_arr)
        fm = meta.setdefault(sid, {"first_ts": 0, "last_ts": 0, "models": set()})
        if file_m["first_ts"] and (not fm["first_ts"] or file_m["first_ts"] < fm["first_ts"]):
            fm["first_ts"] = file_m["first_ts"]
        if file_m["last_ts"] > fm["last_ts"]:
            fm["last_ts"] = file_m["last_ts"]
        fm["models"].update(file_m["models"])
        _JOURNAL_CACHE["turns"][path] = {
            "fp": fp, "arr": list(file_arr),
            "meta": {"first_ts": file_m["first_ts"], "last_ts": file_m["last_ts"], "models": sorted(file_m["models"])},
        }

    # 清掉已不存在的会话文件缓存
    if want is not None:
        for p in list(_JOURNAL_CACHE["turns"].keys()):
            if p not in seen_tp:
                del _JOURNAL_CACHE["turns"][p]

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


def _agent_calls_from_file(path):
    """从单个会话 jsonl 提取主会话发起的 Agent 调用及完成摘要。

    只认真实落盘字段：function_call name='Agent' 的 arguments，以及
    function_call_result 的 output.text。无记录时返回空列表，不虚构关系。
    """
    calls, results = [], {}
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return calls
    with fh:
        for line in fh:
            if '"Agent"' not in line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            kind = obj.get("type")
            if kind == "function_call" and obj.get("name") == "Agent":
                args = obj.get("arguments")
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                if not isinstance(args, dict):
                    args = {}
                calls.append({
                    "callId": obj.get("callId") or obj.get("id") or "",
                    "name": args.get("name") or args.get("subagent_type") or "Agent",
                    "type": args.get("subagent_type") or "",
                    "title": args.get("description") or args.get("name") or "Agent 调用",
                    "prompt": args.get("prompt") or "",
                    "time": ts(obj.get("timestamp")),
                    "status": "completed",
                    "result": "",
                })
            elif kind == "function_call_result" and obj.get("name") == "Agent":
                out = obj.get("output")
                text = out.get("text") if isinstance(out, dict) else (out or "")
                text = str(text)
                if len(text) > 6000:
                    text = text[:6000] + "\n…（结果过长，看板截断展示）"
                results[obj.get("callId")] = {
                    "status": obj.get("status") or "completed",
                    "result": text,
                }
    for c in calls:
        r = results.get(c["callId"], {})
        c["status"] = r.get("status", c["status"])
        c["result"] = r.get("result", "")
    return calls


def collect_agents(known_ids):
    """按会话聚合 Agent 编队数据；按文件指纹缓存，避免实时服务重复重读大文件。"""
    by_sid = {}
    if not os.path.isdir(PROJECTS_DIR):
        return by_sid
    for path in glob.glob(os.path.join(PROJECTS_DIR, "**", "*.jsonl"), recursive=True):
        sid = os.path.splitext(os.path.basename(path))[0]
        if sid not in known_ids:
            continue
        fp = _file_fingerprint(path)
        cached = _JOURNAL_CACHE["agents"].get(path)
        if cached and cached.get("fp") == fp:
            calls = cached.get("calls", [])
        else:
            calls = _agent_calls_from_file(path)
            _JOURNAL_CACHE["agents"][path] = {"fp": fp, "calls": calls}
        if calls:
            by_sid[sid] = calls
    return by_sid


def collect_daily_bill():
    """按事件真实时间聚合每日 Token 与积分。

    与 render.py 的 daily 不同：daily 是按会话 updated 日把整笔积分归因，口径不准；
    这里逐轮读取 rawUsage.credit / rawUsage.total_tokens，按事件毫秒时间戳归日。
    金额字段在宿主全部落盘中均无记录，因此只输出积分，现金由渲染层显示 —。
    按文件指纹缓存，实时服务增量模式下只重读变化的 jsonl。
    """
    if not os.path.isdir(PROJECTS_DIR):
        return {}
    merged = {}
    for path in glob.glob(os.path.join(PROJECTS_DIR, "**", "*.jsonl"), recursive=True):
        fp = _file_fingerprint(path)
        cached = _JOURNAL_CACHE["bill"].get(path)
        if cached and cached.get("fp") == fp:
            per_file = cached.get("days", {})
        else:
            per_file = {}
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        try:
                            o = json.loads(line)
                        except Exception:
                            continue
                        ms = o.get("timestamp")
                        if not isinstance(ms, (int, float)):
                            continue
                        pd = o.get("providerData") or {}
                        ru = pd.get("rawUsage") or {}
                        us = pd.get("usage") or {}
                        tok = _safe_float(ru.get("total_tokens") or us.get("totalTokens") or 0)
                        cr = _safe_float(ru.get("credit") or 0)
                        if not tok and not cr:
                            continue
                        d = day(ms)
                        if not d:
                            continue
                        e = per_file.setdefault(d, {"tok": 0.0, "credit": 0.0, "events": 0})
                        e["tok"] += tok
                        e["credit"] += cr
                        e["events"] += 1
            except OSError:
                per_file = {}
            _JOURNAL_CACHE["bill"][path] = {"fp": fp, "days": per_file}
        for d, e in per_file.items():
            m = merged.setdefault(d, {"tok": 0.0, "credit": 0.0, "events": 0})
            m["tok"] += e["tok"]
            m["credit"] += e["credit"]
            m["events"] += e["events"]
    return {
        d: {"tok": int(round(v["tok"])), "credit": round(v["credit"], 2),
            "events": v["events"]}
        for d, v in sorted(merged.items())
    }


def collect_all(incremental=False):
    """采集一次，返回 payload。

    incremental=True（实时服务用）：按文件指纹复用未变化的会话解析结果，
    只重读变化的 jsonl，并返回真实的采集统计。默认 False 为全量采集（离线快照），
    行为与旧版一致。两种模式口径完全相同，只是是否复用缓存。
    """
    if incremental:
        _reset_collect_stats()
    db = collect_db()
    audit = collect_audit()
    model_events = collect_diagnostics()

    # 逐轮数据：只采集 db 中登记的会话，避免无关存档
    known_ids = {s["id"] for s in db["sessions"]}
    # deep 先跑并统计文件读写；turns 复用同一批指纹结果
    deep = collect_deep_stats(known_ids)
    turns_data = collect_session_turns(known_ids)

    active = [
        {"id": s["id"], "title": s["title"], "updated_ms": s.get("updated_ms", 0)}
        for s in db["sessions"] if s.get("status") == "working"
    ]
    stats = dict(_COLLECT_STATS)
    stats["total"] = len(known_ids)
    stats["incremental"] = incremental

    return {
        "generated": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "db_path": DB_PATH,
        "current_session_id": current_session_id(),
        "current_user_id": db.get("current_user_id", ""),
        "spaces": db.get("spaces", []),
        "sessions": db["sessions"],
        "active_sessions": active,
        "collection_stats": stats,
        "interruptions": db["interruptions"],
        "audit_by_session": audit["by_session"],
        "audit_events": audit["events"],
        "model_events": model_events,
        "turns": turns_data["turns"],
        "turn_meta": turns_data["meta"],
        "deep": deep,
        "agents_by_session": collect_agents(known_ids),
        "daily_bill": collect_daily_bill(),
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
