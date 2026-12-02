# -*- coding: utf-8 -*-
"""
context-insight 看板渲染器
把 collect.py 产出的 JSON 渲染成单文件离线 HTML 看板（对齐 dsh-context 的核心视图）。

用法：
  python render.py --data data.json --out dashboard.html [--scope recent|all|7d|30d]

视图：
  - Context Dashboard：KPI 带、7 日用量图、活跃热力图、 Composition 环、会话卡片
  - Context tab（点击会话）：Stats、Token Trend、File Activity、Agent/命令活动、Events（模型切换/中断）
"""
import argparse
import json
import os
import sys

# HTML 模板从同目录的 dashboard_template.html 读取，占位符 __DASH_DATA__ 替换
HERE = os.path.dirname(os.path.abspath(__file__))
TPL = os.path.join(HERE, "..", "assets", "dashboard_template.html")


def json_for_script(obj):
    """安全嵌入 <script>：所有 < > & 转 unicode 转义，杜绝 </script> 与 <!--<script> 注入。"""
    return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _num(v, default=0):
    """任意值安全转数值；None / 'N/A' / NaN / inf 一律回退。整数计数保持 int，不序列化成 625730353.0。"""
    try:
        f = float(v)
        if f != f or abs(f) == float("inf"):
            return default
        return int(f) if f.is_integer() else f
    except Exception:
        return default


def build_payload(data, scope):
    """在 Python 侧做聚合，降低前端复杂度并便于测试。"""
    sessions = data.get("sessions", []) or []
    # 归一化数值字段：采集数据里可能出现 None / 字符串，聚合前统一兜底
    for s in sessions:
        for k in ("used", "size", "pct", "credit_total", "credit_count", "updated_ms"):
            s[k] = _num(s.get(k), 0)
    audit = data.get("audit_by_session", {})
    model_events = data.get("model_events", [])
    interruptions = data.get("interruptions", [])
    turns_map = data.get("turns", {})
    turn_meta = data.get("turn_meta", {})
    deep = data.get("deep", {})

    # 范围过滤
    if scope in ("7d", "30d", "recent"):
        days = {"7d": 7, "30d": 30, "recent": 14}[scope]
        import datetime
        cutoff = (datetime.datetime.now() - datetime.timedelta(days=days)).strftime("%Y-%m-%d")
        sessions = [s for s in sessions if (s.get("updated") or "")[:10] >= cutoff]

    total_used = sum(s.get("used", 0) for s in sessions)
    total_credit = round(sum(s.get("credit_total", 0) for s in sessions), 2)
    max_used = max((s.get("used", 0) for s in sessions), default=0)
    max_pct = max((s.get("pct", 0) for s in sessions), default=0)
    with_usage = [s for s in sessions if s.get("size")]

    # 7 日按天聚合（积分 + token 快照求和）
    import datetime
    daily = {}
    for i in range(6, -1, -1):
        d = (datetime.datetime.now() - datetime.timedelta(days=i)).strftime("%Y-%m-%d")
        daily[d] = {"credit": 0.0, "used": 0, "sessions": 0}
    for s in sessions:
        d = (s.get("updated") or "")[:10]
        if d in daily:
            daily[d]["credit"] += s.get("credit_total", 0)
            daily[d]["used"] += s.get("used", 0)
            daily[d]["sessions"] += 1
    for d in daily:
        daily[d]["credit"] = round(daily[d]["credit"], 2)

    # 活跃热力图（近 8 周，按会话更新日的累计 Token 加权）
    # 不用积分加权：积分非账单且部分模型不记，几乎全灰；Token 才是真实活跃度信号
    heat = {}
    for s in sessions:
        d = (s.get("updated") or "")[:10]
        if d:
            heat[d] = heat.get(d, 0) + _num((deep.get(s.get("id"), {}) or {}).get("total_tokens"), 0)

    # 模型分布（会话数 + token）
    models = {}
    for s in sessions:
        m = s.get("model") or "未知"
        e = models.setdefault(m, {"count": 0, "used": 0, "credit": 0.0})
        e["count"] += 1
        e["used"] += s.get("used", 0)
        e["credit"] = round(e["credit"] + s.get("credit_total", 0), 2)
    for e in models.values():
        e["credit"] = round(e["credit"], 2)

    # 工作区分布
    workspaces = {}
    for s in sessions:
        cwd = s.get("cwd") or "（无工作区）"
        e = workspaces.setdefault(cwd, {"count": 0, "used": 0})
        e["count"] += 1
        e["used"] += s.get("used", 0)

    # 每个会话附加审计活动与事件、逐轮数据
    totals = {"input": 0, "output": 0, "cached": 0, "reasoning": 0, "requests": 0, "turns": 0, "compacts": 0}
    cur_id = data.get("current_session_id") or ""
    for s in sessions:
        sid = s.get("id")
        # 当前会话只能来自宿主真实环境变量；没有就如实不标记，不用「最近更新」臆测
        s["cur"] = bool(sid and cur_id and sid == cur_id)
        a = audit.get(sid, {})
        s["_files"] = a.get("files", [])
        s["_commands"] = a.get("commands", [])
        s["_audit_events"] = a.get("events", 0)
        s["_model_events"] = [e for e in model_events if e.get("session_id") == sid]
        s["_interruptions"] = [i for i in interruptions if i.get("session_id") == sid]

        # 逐轮序列（浅拷贝字段，避免就地污染源数据）
        raw_turns = turns_map.get(sid, []) or []
        s["_turns"] = [{
            "kind": t.get("kind"), "time": t.get("time", ""), "ts": t.get("ts", 0),
            "model": t.get("model", ""), "input": t.get("input", 0), "output": t.get("output", 0),
            "total": t.get("total", 0), "cached": t.get("cached", 0), "reasoning": t.get("reasoning", 0),
            "brief": t.get("brief", ""), "agent_id": t.get("agent_id", ""),
            "compact_type": t.get("compact_type", ""), "trigger": t.get("trigger", ""),
            "context_tokens": t.get("context_tokens", 0),
        } for t in raw_turns]
        s["_turn_meta"] = turn_meta.get(sid, {})
        # 深度统计：累计 token、轮次/步数、最后消息、九类构成、耗时
        dp = deep.get(sid, {})
        s["_deep"] = {
            "total_tokens": dp.get("total_tokens", 0),
            "input": dp.get("input", 0), "output": dp.get("output", 0),
            "cached": dp.get("cached", 0), "reasoning": dp.get("reasoning", 0),
            "turns": dp.get("turns", 0), "steps": dp.get("steps", 0),
            "compacts": dp.get("compacts", 0),
            "last_message": dp.get("last_message", ""),
            "last_message_time": dp.get("last_message_time", ""),
            "compose": dp.get("compose", {}),
            "activity": dp.get("activity", {}),
            "skills": dp.get("skills", {}),
            "tools": dp.get("tools", {}),
            "programs": dp.get("programs", {}),
            "models": dp.get("models", []),
            "ai_title": dp.get("ai_title", ""),
        }
        for t in raw_turns:
            if t.get("kind") != "turn":
                if t.get("kind") == "compact":
                    totals["compacts"] += 1
                continue
            totals["turns"] += 1
            totals["input"] += t.get("input", 0)
            totals["output"] += t.get("output", 0)
            totals["cached"] += t.get("cached", 0)
            totals["reasoning"] += t.get("reasoning", 0)
            totals["requests"] += t.get("requests", 0)

    # ---- 全局聚合：Token 构成 / 真实事件计数 / 四个排行卡 ----
    compose_keys = ["system", "tools", "user", "injected", "skill", "tool_result", "reply", "thinking", "other"]
    activity_keys = ["roundtrip", "tool_exec"]
    g_compose = dict.fromkeys(compose_keys, 0)
    g_activity = dict.fromkeys(activity_keys, 0)
    g_skills, g_tools, g_programs, g_projects = {}, {}, {}, {}
    g_total_tokens = 0
    g_output_tokens = 0
    g_steps = 0
    for s in sessions:
        d = s.get("_deep", {})
        g_total_tokens += _num(d.get("total_tokens"), 0)
        g_output_tokens += _num(d.get("output"), 0)
        g_steps += _num(d.get("steps"), 0)
        for k in compose_keys:
            g_compose[k] += _num((d.get("compose") or {}).get(k), 0)
        for k in activity_keys:
            g_activity[k] += _num((d.get("activity") or {}).get(k), 0)
        for name, cnt in (d.get("skills") or {}).items():
            g_skills[name] = g_skills.get(name, 0) + cnt
        for name, cnt in (d.get("tools") or {}).items():
            g_tools[name] = g_tools.get(name, 0) + cnt
        for name, cnt in (d.get("programs") or {}).items():
            g_programs[name] = g_programs.get(name, 0) + cnt
        proj = s.get("cwd") or "（无工作区）"
        e = g_projects.setdefault(proj, {"count": 0, "tokens": 0})
        e["count"] += 1
        e["tokens"] += _num(d.get("total_tokens"), 0)

    def topn(dct, n=12):
        return dict(sorted(dct.items(), key=lambda x: -x[1])[:n])

    return {
        "generated": data.get("generated", ""),
        "scope": scope,
        "sessions": sessions,
        "global": {
            "total_tokens": g_total_tokens,
            "output_tokens": g_output_tokens,
            "compose": g_compose,
            "activity": g_activity,
            "compose_keys": compose_keys,
            "activity_keys": activity_keys,
            "skills": topn(g_skills, 12),
            "tools": topn(g_tools, 12),
            "programs": topn(g_programs, 12),
            "projects": dict(sorted(g_projects.items(), key=lambda x: -x[1]["tokens"])[:12]),
            "steps": g_steps,
            "skill_count": len(g_skills), "skill_loads": sum(g_skills.values()),
            "tool_count": len(g_tools), "tool_calls": sum(g_tools.values()),
            "program_count": len(g_programs), "program_runs": sum(g_programs.values()),
        },
        "kpi": {
            "sessions": len(sessions),
            "with_usage": len(with_usage),
            "total_used": total_used,
            "total_credit": total_credit,
            "max_used": max_used,
            "max_pct": max_pct,
            "events": sum(s.get("_audit_events", 0) for s in sessions),
            "turns": totals["turns"],
            "requests": totals["requests"],
            "compacts": totals["compacts"],
            "cache_hit": round(totals["cached"] / totals["input"] * 100, 1) if totals["input"] else 0.0,
        },
        "token_totals": totals,
        "daily": daily,
        "heat": heat,
        "models": models,
        "workspaces": workspaces,
        "agents_by_session": data.get("agents_by_session", {}),
        "daily_bill": data.get("daily_bill", {}),
        "current_user_id": data.get("current_user_id", ""),
        "spaces": data.get("spaces", []),
        "db_path": data.get("db_path", ""),
    }


def _load_template():
    tpl_path = os.path.normpath(TPL)
    if not os.path.exists(tpl_path):
        raise SystemExit("找不到看板模板：" + tpl_path)
    with open(tpl_path, encoding="utf-8") as f:
        return f.read()


def serve(args, tpl):
    """本地实时服务：只绑 127.0.0.1，页面首次加载/切回/手动刷新都会现场重采。"""
    import time
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urlparse

    class StrictServer(ThreadingHTTPServer):
        allow_reuse_address = False  # 端口被占用时确实报错并顺延，不与别的进程抢同一端口

    sys.path.insert(0, HERE)
    import collect as C

    cache = {"ts": 0.0, "payload": None, "lock": threading.Lock()}

    def get_payload():
        # 10 秒去重缓存：既保证切回能看到新数据，又避免频繁扫盘
        with cache["lock"]:
            now = time.time()
            if cache["payload"] is not None and (now - cache["ts"]) < 10:
                return cache["payload"]
            data = C.collect_all(incremental=True)
            p = build_payload(data, args.scope)
            p["live"] = True
            p["collection_stats"] = data.get("collection_stats", {})
            p["active_sessions"] = data.get("active_sessions", [])
            p["current_session_id"] = data.get("current_session_id", "")
            cache["payload"] = p
            cache["ts"] = time.time()
            return p

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, body, ctype):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            # 只放行本机用途：无 Origin（同源页面/curl）与 file:// 页面（Origin: null）。
            # 不用 "*"，避免任意外部网站在用户浏览器里偷读本机会话标题/用量。
            origin = self.headers.get("Origin")
            if origin is None or origin == "null" or origin.startswith("http://127.0.0.1:") or origin.startswith("http://localhost:"):
                self.send_header("Access-Control-Allow-Origin", "null" if origin == "null" else (origin or "null"))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/ping":
                # 轻量存活探针：秒回、不触发采集，专供启动器判断服务是否已在跑。
                self._send(b'{"ok":true}', "application/json; charset=utf-8")
            elif path == "/api/snapshot":
                p = get_payload()  # 只有真实需要的路径才扫盘
                body = json.dumps(p, ensure_ascii=False).encode("utf-8")
                self._send(body, "application/json; charset=utf-8")
            elif path in ("/", "", "/index.html"):
                p = get_payload()
                html = tpl.replace("__DASH_DATA__", json_for_script(p))
                self._send(html.encode("utf-8"), "text/html; charset=utf-8")
            else:
                self.send_error(404)  # 404 不触发采集

        def log_message(self, fmt, *a):
            pass  # 静默，避免刷屏

    # 端口被占用不再崩溃：从指定端口起顺延找空闲端口（最多试 20 个）
    srv = None
    port = args.port
    for cand in range(args.port, args.port + 20):
        try:
            srv = StrictServer(("127.0.0.1", cand), H)
            port = cand
            break
        except OSError:
            continue
    if srv is None:
        raise SystemExit("端口 %d-%d 都被占用，请用 --port 指定其它端口" % (args.port, args.port + 19))
    url = "http://127.0.0.1:%d" % port
    print("Context Insight 实时服务：" + url, file=sys.stderr)
    if port != args.port:
        print("提示：默认端口 %d 被占用，已自动改用 %d" % (args.port, port), file=sys.stderr)
    print("首次加载 / 切回页面 / 手动刷新 都会现场重采（10 秒内复用缓存）；Ctrl+C 停止。", file=sys.stderr)
    # 把实际地址写进系统临时目录：skill 安装目录可能只读，且多用户不能共享同一状态文件。
    # 启动器/入口页从此处读取，端口顺延时才不会跳错地址。
    import tempfile
    url_file = os.path.join(tempfile.gettempdir(), "context-insight-service-url.txt")
    try:
        with open(url_file, "w", encoding="utf-8") as f:
            f.write(url)
    except Exception:
        pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。", file=sys.stderr)
    finally:
        srv.server_close()
        try:
            if os.path.exists(url_file):
                with open(url_file, encoding="utf-8") as f:
                    if f.read().strip() == url:
                        os.remove(url_file)
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", help="collect.py 产出的 JSON；--serve 模式下忽略")
    ap.add_argument("--out", help="输出 HTML 文件；非 --serve 模式必填")
    ap.add_argument("--scope", default="all", choices=["all", "7d", "30d", "recent"])
    ap.add_argument("--serve", action="store_true", help="启动本地实时服务（绑定 127.0.0.1，页面切回时现场采集）")
    ap.add_argument("--port", type=int, default=8765, help="本地服务端口，默认 8765")
    args = ap.parse_args()

    tpl = _load_template()
    if args.serve:
        serve(args, tpl)
        return

    if not args.data or not args.out:
        raise SystemExit("离线快照模式需要 --data 和 --out；实时模式用 --serve [--port]")

    with open(args.data, encoding="utf-8") as f:
        data = json.load(f)
    payload = build_payload(data, args.scope)
    payload["live"] = False
    html = tpl.replace("__DASH_DATA__", json_for_script(payload))

    with open(args.out, "w", encoding="utf-8") as f:
        f.write(html)
    print("rendered ->", args.out, file=sys.stderr)
    print("sessions:", payload["kpi"]["sessions"], "scope:", args.scope, file=sys.stderr)


if __name__ == "__main__":
    main()
