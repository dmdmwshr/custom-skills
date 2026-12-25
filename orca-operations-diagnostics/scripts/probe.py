"""Compare documented Orca surfaces without executing the operation being checked.

--online additionally reads the official doc index and the latest release tag (public, no login, generic client name),
so a version change can be seen as: installed vs latest release, and whether the documentation index grew.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.request

DOCS_INDEX = "https://orca.dev/docs/llms.txt"
LATEST_RELEASE = "https://api.github.com/repos/stablyai/orca/releases/latest"


def executable():
    selected = os.environ.get("ORCA_CLI_COMMAND")
    if not selected:
        selected = ("orca-dev" if os.environ.get("ORCA_DEV_REPO_ROOT") else
                    "orca-ide" if sys.platform.startswith("linux") else "orca")
    exe = shutil.which(selected)
    if not exe:
        raise FileNotFoundError("所选主机找不到 Orca，核实相应官方入口")
    return exe


def read(exe, *args):
    p = subprocess.run([exe, *args], capture_output=True, timeout=30)
    if p.returncode:
        raise ValueError("Orca 查询失败 " + args[0])
    return p.stdout.decode("utf-8-sig")


def probe(exe, run=read):
    version = run(exe, "--version").strip()
    guide = run(exe, "skills", "get", "orca-cli")
    catalog = json.loads(run(exe, "agent-context", "--json"))
    names = sorted(c["command"] for c in catalog["commands"])
    parent = run(exe, "bot", "--help")
    try:
        exact = run(exe, "bot", "new-chat", "--help")
        help_found = bool(re.search(r"(?im)^usage: .*?bot new-chat\b", exact))
    except (ValueError, subprocess.TimeoutExpired):
        help_found = None
    try:
        status = json.loads(run(exe, "status", "--json"))["result"]
        runtime = status["runtime"]
        host = status["target"]["kind"]
    except (ValueError, KeyError, subprocess.TimeoutExpired):
        host, runtime = None, {}
    return dict(cli=version, runtime=runtime.get("appVersion"), target=host,
                ready=runtime.get("reachable"), guide=bool(guide.strip()),
                count=len(names), count_matches=catalog.get("commandCount") == len(names),
                indexed="bot new-chat" in names,
                parent_help=bool(re.search(r"\bnew-chat\b", parent)),
                exact_help=help_found, effect="unverified", commands=names)


def online(opener=urllib.request.urlopen, timeout=20):
    """Official doc index size/hash and the latest release tag. Any failure becomes None for that field (unknown, not 'none')."""
    def get(url):
        req = urllib.request.Request(url, headers={"User-Agent": "orca-doc-check/1.0"})
        try:
            with opener(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", "replace")
        except OSError:
            return None
    index = get(DOCS_INDEX)
    links = re.findall(r"\]\((https://orca\.dev/docs(?:/[^)\s]*)?)\)", index or "")
    # 原文链接不算页面：旧格式在 /docs/raw/ 下，2026-12-24 起是页面地址加 .md
    raw = "https://orca.dev/docs/raw"
    pages = sorted({u for u in links if u != raw and not u.startswith(raw + "/") and not u.endswith(".md")}) or None
    try:
        tag = json.loads(get(LATEST_RELEASE) or "null")
        latest = tag.get("tag_name") if isinstance(tag, dict) else None
    except ValueError:
        latest = None
    return dict(docs_pages=len(pages) if pages is not None else None,
                docs_index_sha=hashlib.sha256("\n".join(pages).encode()).hexdigest()[:12] if pages else None,
                latest_release=latest)


def compare(old, new):
    a, b = set(old["commands"]), set(new["commands"])
    return {"added": sorted(b-a), "removed": sorted(a-b),
            "changes": {k: [old.get(k), new.get(k)] for k in (
                "cli", "runtime", "target", "ready", "count", "indexed", "parent_help", "exact_help",
                "docs_pages", "docs_index_sha", "latest_release")
                if old.get(k) != new.get(k)}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="包含命令名，供离线比较")
    parser.add_argument("--online", action="store_true", help="另读官方文档索引与最新发布版本（公开接口，只带通用客户端名）")
    parser.add_argument("--compare", type=Path, nargs=2, metavar=("BEFORE", "AFTER"))
    opt = parser.parse_args()
    if opt.compare:
        result = compare(*(json.loads(p.read_text(encoding="utf-8-sig")) for p in opt.compare))
    else:
        result = probe(executable())
        if opt.online:
            result.update(online())
        if not opt.full:
            result.pop("commands")
    print(json.dumps(result, ensure_ascii=False, indent=2))
