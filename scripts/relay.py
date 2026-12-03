# -*- coding: utf-8 -*-
"""relay.py — Actions 接力器：本轮结束后立即 dispatch 下一轮。

背景：GitHub Actions cron 高峰期延迟可达 1 小时甚至丢弃（2026-12-03 实测
08:30 计划 09:27 才起跑）。接力模式绕过调度延迟：cron 只启动当天第一轮，
之后每轮结束前由本脚本 dispatch 下一轮（concurrency 串行排队，无缝衔接）。

停止条件（双保险）：
- 北京时间 ≥ 21:30 不再接力（用户要求深夜不刷）
- 轮次 ≥ 15 防异常失控
"""
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
STOP_HOUR = 21  # 21:30 停
STOP_MIN = 30
MAX_ROUND = 15


def main() -> None:
    round_ = int(os.environ.get("CHAIN_ROUND", "1"))
    now = datetime.now(CST)
    if round_ >= MAX_ROUND:
        print(f"已达轮次上限 {MAX_ROUND}，今日接力结束")
        return
    if (now.hour, now.minute) >= (STOP_HOUR, STOP_MIN):
        print(f"北京时间 {now:%H:%M} 已过 {STOP_HOUR}:{STOP_MIN:02d}，今日接力结束")
        return
    token = os.environ.get("GH_TOKEN", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not (token and repo):
        print("缺少 GH_TOKEN/GITHUB_REPOSITORY，不接力")
        return
    body = json.dumps({"ref": "main",
                       "inputs": {"chain_round": str(round_ + 1)}})
    r = subprocess.run(
        ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-X", "POST",
         "-H", f"Authorization: Bearer {token}",
         "-H", "Accept: application/vnd.github+json",
         f"https://api.github.com/repos/{repo}/actions/workflows/cx-watch.yml/dispatches",
         "-d", body],
        capture_output=True, text=True, timeout=30)
    code = r.stdout.strip()
    ok = code == "204"
    print(f"第 {round_} 轮结束，接力第 {round_ + 1} 轮：{'已触发' if ok else '触发失败 ' + code}")


if __name__ == "__main__":
    main()