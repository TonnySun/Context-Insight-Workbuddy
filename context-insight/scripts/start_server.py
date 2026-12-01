#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨平台看板启动器：探测本地服务 -> 未启动则拉起 -> 打开浏览器。

只用 Python 标准库，无第三方依赖。作为纯源码脚本，可随 Skill 包分发。

用法：
    python start_server.py
    python3 start_server.py
可选：--no-browser 只启动服务不开浏览器；--port 指定起始端口（默认 8765）。
"""
import argparse
import os
import socket
import subprocess
import sys
import time
import urllib.request
import urllib.error
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
RENDER = os.path.join(HERE, "render.py")
PORTS = range(8765, 8795)  # 与 render.py 端口顺延范围一致


def port_open(port):
    """快速 TCP 探测，短超时，避免 urlopen 在某些端口上挂起。"""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


def probe(port):
    """探测某端口是否有本插件的实时服务。

    优先探 /ping（服务端轻量端点、秒回、不触发采集）。若对方是不知道 /ping
    的旧版服务（返回 404），退回 /api/snapshot 判断。超时给 3 秒兜底。
    """
    if not port_open(port):
        return False
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/ping" % port, timeout=3) as r:
            if r.status == 200:
                return '"ok"' in r.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        if e.code != 404:  # 404 说明是旧版服务，走下面的兼容分支
            return False
    except Exception:
        return False
    # 兼容旧版：没有 /ping 端点时靠 /api/snapshot 判断
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/snapshot?probe=1" % port, timeout=3) as r:
            if r.status == 200:
                data = r.read().decode("utf-8", "ignore")
                return "global" in data and "kpi" in data
    except Exception:
        return False
    return False


def find_service():
    for p in PORTS:
        if probe(p):
            return p
    return None


def start_service(port):
    """后台启动 render.py --serve，并让它脱离父进程常驻。

    关键点：仅用 CREATE_NO_WINDOW 启动的子进程会绑在调用方进程组上，
    调用方（如 Agent 的一次命令）结束，服务随之被回收。必须加
    DETACHED_PROCESS + CREATE_NEW_PROCESS_GROUP 让它独立；再尝试
    CREATE_BREAKAWAY_FROM_JOB 脱离作业对象（某些宿主把命令放进 job，
    不加这个仍会被连带结束）。若宿主 job 不允许 breakaway，则退回不带它的组合。
    """
    cmd = [sys.executable, RENDER, "--serve", "--port", str(port)]
    base = dict(cwd=HERE, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    if os.name == "nt":
        detached = 0x00000008      # DETACHED_PROCESS
        new_group = 0x00000200     # CREATE_NEW_PROCESS_GROUP
        no_window = 0x08000000     # CREATE_NO_WINDOW
        breakaway = 0x01000000     # CREATE_BREAKAWAY_FROM_JOB
        try:
            return subprocess.Popen(cmd, creationflags=detached | new_group | no_window | breakaway, **base)
        except OSError:
            return subprocess.Popen(cmd, creationflags=detached | new_group | no_window, **base)
    return subprocess.Popen(cmd, start_new_session=True, **base)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    port = find_service()
    if port:
        print("复用已运行的服务：http://127.0.0.1:%d" % port)
    else:
        print("未检测到服务，正在启动（起始端口 %d，占用会自动顺延）..." % args.port)
        start_service(args.port)
        for _ in range(15):
            time.sleep(0.5)
            port = find_service()
            if port:
                break
        if not port:
            print("启动失败：请手动运行 python %s --serve --port %d" % (RENDER, args.port))
            sys.exit(1)
        print("服务已启动：http://127.0.0.1:%d" % port)

    url = "http://127.0.0.1:%d/" % port
    print("看板地址：" + url)
    if not args.no_browser:
        webbrowser.open(url)
        print("已在默认浏览器打开。")
    print("停止服务：找到 render.py --serve 进程并结束；或说「关闭看板」。")


if __name__ == "__main__":
    main()
