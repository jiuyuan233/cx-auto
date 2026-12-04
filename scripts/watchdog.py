# -*- coding: utf-8 -*-
"""watchdog.py — 凌晨看门狗：检查接力链是否存活，死了就拉起。

存活判定：最近一棒接力器（cx-relay.yml）
- status 为 in_progress/pending/queued/waiting → 正在睡/排队，链活着
- 已完成 → updated_at 距今 <40 分钟 → 棒间隔 ~21 分钟，40 分钟没动静
  = 至少丢两棒 = 链死；40 分钟内 = 上一棒刚结束，正常
链死 → dispatch cx-relay 拉起新链。白天另有每小时 :37 cron tick 班
兜底自愈（tick 结尾会重新递棒），看门狗只补凌晨这个兜底盲区。
"""
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
STALE_MIN = 40  # 棒间隔 ~21 分钟，超 40 分钟没动静 = 链死
TOKEN = os.environ.get("GH_TOKEN", "")
REPO = os.environ.get("REPO", "")


def main() -> None:
    if not (TOKEN and REPO):
        print("缺少 GH_TOKEN/REPO，看门狗退出")
        return
    url = (f"https://api.github.com/repos/{REPO}"
           f"/actions/workflows/cx-relay.yml/runs?per_page=1")
    r = subprocess.run(["curl", "-s", "-m", "30", "-H",
                        f"Authorization: Bearer {TOKEN}", url],
                       capture_output=True, text=True, timeout=40,
                       encoding="utf-8")
    runs = json.loads(r.stdout).get("workflow_runs", [])
    if not runs:
        print("无任何接力器运行记录 → 拉起新链")
        relay()
        return
    last = runs[0]
    if last["status"] in ("in_progress", "pending", "queued", "waiting"):
        print(f"最新一棒 #{last['run_number']} {last['status']}，链存活，不管")
        return
    updated = datetime.fromisoformat(
        last["updated_at"].replace("Z", "+00:00")).astimezone(CST)
    gap = (datetime.now(CST) - updated).total_seconds() / 60
    now = datetime.now(CST)
    print(f"最新一棒 #{last['run_number']} 于北京 {updated:%H:%M} 结束"
          f"（距今 {gap:.0f} 分钟），当前 {now:%H:%M}")
    if gap < STALE_MIN:
        print("仍在正常间隔内，链存活，不管")
        return
    print(f"超过 {STALE_MIN} 分钟无动静 → 链死，拉起新链")
    relay()


def relay() -> None:
    r = subprocess.run(
        ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-X", "POST",
         "-H", f"Authorization: Bearer {TOKEN}",
         "-H", "Accept: application/vnd.github+json",
         f"https://api.github.com/repos/{REPO}"
         f"/actions/workflows/cx-relay.yml/dispatches",
         "-d", json.dumps({"ref": "main"})],
        capture_output=True, text=True, timeout=40, encoding="utf-8")
    code = r.stdout.strip()
    print(f"拉起接力链：{'成功' if code == '204' else '失败 ' + code}")


if __name__ == "__main__":
    main()