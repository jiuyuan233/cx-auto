# -*- coding: utf-8 -*-
"""定时任务体系（2026-12-07 从零重写）：班次门禁、课程轮转、账本。

设计不变式：
- 班次完全无状态，一切决策只读账本 data/runtime.json（随班次入仓）
- 触发双线错峰 10 分钟，任一线漏发/延迟由另一线接住：
    主路 GitHub 自带 cron   北京 08:37 / 14:37（workflow 内 UTC 00:37 / 06:37）
    备路 cron-job.org       北京 08:47 / 14:47（POST workflow_dispatch）
- 唯一防重复机制 = 运行前检查（gate）：
    夜间门  北京 21:00-08:15 一律跳过，任何触发源不可破
    间隔门  距上一班启动 <345 分钟（班长 330 + 缓冲 15）空转秒退，
            force=true 可绕过（网页 Run workflow 手动补班专用）
    并发    workflow concurrency 串行兜底（真并发时排队）
- 课程轮转：单课距上次尝试 <45 分钟跳过（失败不烧风控）；到期的按
  「有错误优先、最久未试优先」排序，班内预算内公平轮转，刷不完下一班继续。
"""
import json
import os
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
LEDGER_PATH = "data/runtime.json"

RUN_BUDGET_MIN = int(os.environ.get("RUN_BUDGET_MIN", "330"))  # 单班刷课预算
NIGHT_START = (21, 0)     # 北京 21:00 后不刷
MORNING_START = (8, 15)   # 北京 08:15 前不刷
DEDUP_WINDOW_MIN = 345    # 间隔门：班长 330 + 缓冲 15（班距 360 > 345，正常班放行）
COURSE_RETRY_MIN = 45     # 单课两次尝试最小间隔


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def load_ledger() -> dict:
    try:
        rt = json.load(open(LEDGER_PATH, encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        rt = {}
    for k in ("last_try", "last_ok", "errors", "pushed", "progress"):
        rt.setdefault(k, {})
    return rt


def save_ledger(rt: dict) -> None:
    os.makedirs("data", exist_ok=True)
    with open(LEDGER_PATH, "w", encoding="utf-8") as f:
        json.dump(rt, f, ensure_ascii=False, indent=1)


def parse_iso(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def force_enabled() -> bool:
    return os.environ.get("FORCE", "").lower() == "true"


def gate(now: datetime, ledger: dict, force: bool = False) -> str | None:
    """班次运行前检查。返回 None=放行；str=拒绝原因（调用方直接 log）。

    门序：夜间门（硬门，force 不可破）→ 间隔门（force 可绕）。
    时间与账本由调用方传入，纯函数可离线单测。"""
    cur = (now.hour, now.minute)
    if cur >= NIGHT_START or cur < MORNING_START:
        return f"北京时间 {now:%H:%M} 夜间时段（21:00-08:15），本班次跳过"
    last = parse_iso(ledger.get("last_tick"))
    if last is None:
        return None
    gap = (now - last).total_seconds() / 60
    if gap < DEDUP_WINDOW_MIN and not force:
        return (f"距上一班仅 {gap:.0f} 分钟（<{DEDUP_WINDOW_MIN}），"
                f"运行前检查：本班空转退出")
    return None


def shift_deadline(now: datetime) -> float:
    """班内刷课 deadline =「预算耗尽」与「当日 21:00 硬停」的较早者：
    预算自班次启动时刻（now）起算；启动再晚也会在 21:00 整被截断，绝不越线。"""
    stop = now.replace(hour=NIGHT_START[0], minute=NIGHT_START[1],
                       second=0, microsecond=0)
    return min(now.timestamp() + RUN_BUDGET_MIN * 60, stop.timestamp())


def pick_courses(ledger: dict, courses: list[dict],
                 now: datetime) -> list[dict]:
    """课程轮转调度（纯函数）。"""
    items = []
    for c in courses:
        k = c["cid"] + c["clazz"]
        last = parse_iso(ledger.get("last_try", {}).get(k))
        gap = (now - last).total_seconds() / 60 if last else 10 ** 9
        if gap < COURSE_RETRY_MIN:
            continue
        items.append((0 if k in ledger.get("errors", {}) else 1, -gap, c))
    items.sort(key=lambda t: (t[0], t[1]))
    return [t[2] for t in items]
