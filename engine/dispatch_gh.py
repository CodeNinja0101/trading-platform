"""Trigger GitHub Actions paper-orb.yml at 09:14 IST via workflow_dispatch (100% stdlib)."""

import json
import os
import subprocess
import urllib.request


def get_github_token() -> str:
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if tok.strip():
        return tok.strip()
    p = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        text=True,
        capture_output=True,
    )
    kv = dict(line.split("=", 1) for line in p.stdout.splitlines() if "=" in line)
    return kv.get("password", "").strip()


def dispatch_paper_orb(owner: str = "CodeNinja0101", repo: str = "trading-platform") -> int:
    token = get_github_token()
    if not token:
        raise RuntimeError("No GITHUB_TOKEN or git credential found")
    url = f"https://api.github.com/repos/{owner}/{repo}/actions/workflows/paper-orb.yml/dispatches"
    req = urllib.request.Request(
        url,
        data=json.dumps({"ref": "main", "inputs": {"once": "false"}}).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "nse-paper-orb-dispatcher/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return int(resp.status)


if __name__ == "__main__":
    code = dispatch_paper_orb()
    print(f"Dispatched paper-orb.yml: HTTP {code}")
