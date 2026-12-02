#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把本目录推送为 GitHub 公开仓库。token 不写入仓库、不回显。

token 来源优先级：
  1) 仓库外的 .workbuddy/github_cred.json（本机已保存的凭据文件）
  2) 环境变量 GH_TOKEN（发给别人时走这条，文件不存在则自动回退）

用法：
  python 上传GitHub.py
  GH_TOKEN=ghp_xxx python 上传GitHub.py   # 换账号或本机没有凭据文件时

脚本会：验 token -> 建公开仓库(已存在则跳过) -> git init/add/commit ->
        用一次性内联 URL 推送(带 --force 仅首次建仓) -> 核验远程分支 -> 清除痕迹。
"""
import os
import subprocess
import sys
import json
import urllib.request
import urllib.error

REPO = "Context-Insight-Workbuddy"
OWNER = "TonnySun"
DESC = "Context Insight - WorkBuddy context & token usage observability skill (v1.1.2)"
HERE = os.path.dirname(os.path.abspath(__file__))


def run(cmd, **kw):
    return subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, **kw)


def api(method, path, token, payload=None):
    url = "https://api.github.com" + path
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "context-insight-publish")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")
        try:
            body = json.loads(body)
        except Exception:
            pass
        return e.code, body


def load_token():
    """优先读仓库外的凭据文件，失败再回退环境变量。绝不把 token 写入仓库。"""
    cred = os.path.normpath(os.path.join(
        os.path.dirname(HERE), ".workbuddy", "github_cred.json"))
    if os.path.isfile(cred):
        try:
            with open(cred, encoding="utf-8") as f:
                obj = json.load(f)
            t = str(obj.get("token") or "").strip()
            if t:
                return t, "凭据文件 .workbuddy/github_cred.json"
        except Exception:
            pass
    return os.environ.get("GH_TOKEN", "").strip(), "环境变量 GH_TOKEN"


def main():
    token, source = load_token()
    if not token:
        print("错误：未找到凭据。请在仓库外的 .workbuddy/github_cred.json 保存 classic PAT，"
              "或设置环境变量 GH_TOKEN 后重试。")
        sys.exit(1)
    print("token 来源：", source)

    # 1. 验 token
    code, me = api("GET", "/user", token)
    if code != 200:
        print("token 验证失败：HTTP", code, me)
        sys.exit(1)
    print("token 验证通过：", me.get("login"))

    # 2. 建仓库（已存在则跳过）
    code, repo = api("POST", "/user/repos", token, {
        "name": REPO, "description": DESC, "private": False, "auto_init": False,
    })
    if code == 201:
        print("已创建公开仓库：", repo.get("html_url"))
    elif code == 422 and "already exists" in str(repo):
        print("仓库已存在，跳过创建。")
    else:
        print("建仓失败：HTTP", code, repo)
        sys.exit(1)

    # 3. git init / 仓库级提交身份 / add / commit
    # 用 GitHub 账号 + noreply 邮箱，只作用于本仓库，不污染用户全局 git 配置。
    login = me.get("login")
    for cmd in (
        ["git", "init", "-q"],
        ["git", "config", "user.name", login],
        ["git", "config", "user.email", "%s@users.noreply.github.com" % login],
        ["git", "add", "-A"],
    ):
        r = run(cmd)
        if r.returncode != 0:
            print("git 步骤失败：", cmd, r.stderr)
            sys.exit(1)
    r = run(["git", "commit", "-m", "Release v1.1.2: WorkBuddy context-insight skill"])
    if r.returncode != 0 and "nothing to commit" not in (r.stdout + r.stderr):
        print("commit 失败：", r.stderr)
        sys.exit(1)
    run(["git", "branch", "-M", "main"])

    # 4. 一次性内联 URL 推送，token 不写入 .git/config
    push_url = "https://%s:%s@github.com/%s/%s.git" % (me.get("login"), token, OWNER, REPO)
    r = run(["git", "push", "-u", push_url, "main"])
    # 从内存里抹掉 URL 引用
    del push_url
    if r.returncode != 0:
        print("推送失败：", r.stderr)
        sys.exit(1)
    print("推送成功。")

    # 5. 核验远程分支
    code, refs = api("GET", "/repos/%s/%s/branches" % (OWNER, REPO), token)
    if code == 200:
        print("远程分支：", [b.get("name") for b in refs])
    print("仓库地址：https://github.com/%s/%s" % (OWNER, REPO))
    print("提醒：推送成功后可到 GitHub Settings → Developer settings → Personal access tokens 删除该 PAT。")


if __name__ == "__main__":
    main()
