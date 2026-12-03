# -*- coding: utf-8 -*-
"""relay.py — 接力器决策：北京时间 21:30 前触发下一轮刷课 + 下一棒接力。

双 dispatch（模式对齐 personal-assistant relay.yml）：
- cx-watch.yml（chain_round+1）：下一轮刷课（串行排队）
- cx-relay.yml：下一棒接力（睡 20-35 分钟后再递）

停止条件：北京时间 ≥ 21:30（用户要求深夜不刷）/ 轮次 ≥ 15 防失控。
cron 兜底：链断时错峰 cron 自动点火重建（链自愈）。
"""
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
STOP_HOUR, STOP_MIN = 21, 30
MAX_ROUND = 15
REPO = os.environ.get("REPO", "")
TOKEN = os.environ.get("GH_TOKEN", "")


def dispatch(workflow: str, inputs: dict | None = None) -> str:
    body = {"ref": "main"}
    if inputs:
        body["inputs"] = inputs
    r = subprocess.run(
        ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-X", "POST",
         "-H", f"Authorization: Bearer {TOKEN}",
         "-H", "Accept: application/vnd.github+json",
         f"https://api.github.com/repos/{REPO}/actions/workflows/{workflow}/dispatches",
         "-d", json.dumps(body)],
        capture_output=True, text=True, timeout=30)
    return r.stdout.strip()


def main() -> None:
    round_ = int(os.environ.get("CHAIN_ROUND", "1"))
    now = datetime.now(CST)
    if round_ >= MAX_ROUND:
        print(f"已达轮次上限 {MAX_ROUND}，今日接力结束")
        return
    if (now.hour, now.minute) >= (STOP_HOUR, STOP_MIN):
        print(f"北京时间 {now:%H:%M} 已过 {STOP_HOUR}:{STOP_MIN:02d}，今日接力结束")
        return
    if not (TOKEN and REPO):
        print("缺少 GH_TOKEN/REPO，不接力")
        return
    nxt = round_ + 1
    c1 = dispatch("cx-watch.yml", {"chain_round": str(nxt)})
    c2 = dispatch("cx-relay.yml")
    print(f"第 {round_} 轮结束（北京 {now:%H:%M}）→ 下一轮刷课 {'✓' if c1 == '204' else '✗' + c1}"
          f"，下一棒接力 {'✓' if c2 == '204' else '✗' + c2}")


if __name__ == "__main__":
    main()