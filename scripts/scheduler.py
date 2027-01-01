# -*- coding: utf-8 -*-
"""定时任务体系（2026-12-07 从零重写）：班次门禁、课程轮转、账本。

设计不变式：
- 班次完全无状态，一切决策只读账本 data/runtime.json（随班次入仓）
- 触发双线错峰 10 分钟，任一线漏发/延迟由另一线接住：
    主路 GitHub 自带 cron   北京 08:37 / 14:37（workflow 内 UTC 00:37 / 06:37）
    备路 cron-job.org       北京 08:47 / 14:47（POST workflow_dispatch）
- 时间门禁 = 运行前检查（gate）：
    夜间门  北京 21:00-08:15 所有云端触发源一律跳过；本地全天不执行课程
    间隔门  距上一班启动 <345 分钟（班长 330 + 缓冲 15）空转秒退，
            force=true 可绕过（网页 Run workflow 手动补班专用）
    并发    preflight 拒绝重复任务，watch 共享 cx-watch 并发锁，取得锁后复检时间
- 课程轮转：单课距上次尝试 <45 分钟跳过（失败不烧风控）；到期的按
  「有错误优先、最久未试优先」排序，班内预算内公平轮转，刷不完下一班继续。
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
LEDGER_PATH = "data/runtime.json"

PRIORITY_PATH = "data/course_priority.txt"   # 人工可编辑的课程优先级表


def load_priority(path: str = PRIORITY_PATH) -> dict[str, int]:
    """读取人工维护的课程优先级表：每行 `课程名 权重`（空格/tab 分隔），
    `#` 开头为注释。权重范围 0–100，越大越先刷；0 = 显式禁用该课程。
    解析失败的行跳过（不影响其余行）。"""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
    except FileNotFoundError:
        return {}
    pri: dict[str, int] = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # 课程名称可能含空格；权重固定在行尾，因此从右侧拆分。
        parts = line.rsplit(None, 1)
        if len(parts) < 2:
            continue
        name, w = parts[0].strip(), parts[1].strip()
        try:
            weight = int(w)
        except ValueError:
            print(f"# 课程优先级：权重非整数，跳过该行: {line}", file=sys.stderr)
            continue
        if not 0 <= weight <= 100:
            print(f"# 课程优先级：权重须在 0–100，跳过该行: {line}", file=sys.stderr)
            continue
        pri[name] = weight
    return pri


def ensure_priority_file(courses: list[dict], path: str = PRIORITY_PATH) -> None:
    """创建优先级表，并将每个新发现的课程以权重 50 追加。

    已有课程条目及手动权重保持不变；重复调用不会重复追加。"""
    is_new = not os.path.exists(path)
    if is_new:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("# 课程优先级（本文件可手动编辑；网页改完 commit 即在下一班生效）\n")
            f.write("# 格式：课程名 权重（0–100；0 = 不刷，100 = 最高优先级；默认 50）\n")
            f.write("# 名称支持部分匹配（写「军事理论」可匹配「军事理论（同济大学版）」）\n")
            f.write("# 新发现的课程会自动追加为 50；已有课程的手动设置保持不变\n")
            f.write("# 删除本文件即恢复默认调度\n")
    existing = load_priority(path)
    known_names = set(existing)
    new_names = list(dict.fromkeys(
        name for c in courses
        if (name := str(c.get("name", "")).strip()) and name not in known_names
    ))
    if not new_names:
        return
    with open(path, "a", encoding="utf-8") as f:
        if not is_new:
            f.write("\n# ——新发现课程，自动加入（默认权重 50）——\n")
        for name in new_names:
            f.write(f"{name} 50\n")
    action = "已生成" if is_new else "已追加新课程"
    print(f"# 课程优先级表{action}: {path}（{len(new_names)} 门默认权重 50）", file=sys.stderr)

RUN_BUDGET_MIN = int(os.environ.get("RUN_BUDGET_MIN", "330"))  # 单班刷课预算
NIGHT_START = (21, 0)     # 北京 21:00 后不刷
MORNING_START = (8, 15)   # 北京 08:15 前不刷
DEDUP_WINDOW_MIN = 345    # 间隔门：班长 330 + 缓冲 15（班距 360 > 345，正常班放行）
COURSE_RETRY_MIN = 45     # 单课两次尝试最小间隔


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def load_ledger() -> dict:
    try:
        with open(LEDGER_PATH, encoding="utf-8") as f:
            rt = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        rt = {}
    for k in ("last_try", "last_ok", "errors", "pushed", "progress"):
        rt.setdefault(k, {})
    return rt


def save_ledger(rt: dict) -> None:
    os.makedirs("data", exist_ok=True)
    tmp = LEDGER_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(rt, f, ensure_ascii=False, indent=1)
    os.replace(tmp, LEDGER_PATH)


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
    now = now.astimezone(CST)
    if not daytime(now):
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
    now = now.astimezone(CST)
    if not daytime(now):
        return now.timestamp()
    stop = now.replace(hour=NIGHT_START[0], minute=NIGHT_START[1],
                       second=0, microsecond=0)
    return min(now.timestamp() + RUN_BUDGET_MIN * 60, stop.timestamp())


def _match_weight(name: str, priority: dict[str, int]) -> int | None:
    """课程名与优先级表的部分匹配：key 是课程名的子串，或课程名是 key
    的子串（用户写短名即可匹配全名）。多个 key 命中时取**最大权重**。"""
    if name in priority:
        return priority[name]
    best: int | None = None
    low = name.lower()
    for key, wgt in priority.items():
        k = key.lower().strip()
        if not k:
            continue
        if k in low or low in k:
            if best is None or wgt > best:
                best = wgt
    return best


def pick_courses(ledger: dict, courses: list[dict],
                 now: datetime, priority: dict[str, int] | None = None
                 ) -> list[dict]:
    """课程轮转调度（纯函数）。

    priority（人工维护的课程优先级表，可为 None）：
      权重 1–100 的课程按权重降序优先刷（同权重按「有错误优先、最久未试」）；
      权重 0 = 显式禁用该课程（跳过不刷）；
      未列出的课程排在已列课程之后，按原有规则刷。
    """
    out: list[tuple] = []
    listed: list[tuple] = []
    for c in courses:
        k = c["cid"] + c["clazz"]
        last = parse_iso(ledger.get("last_try", {}).get(k))
        gap = (now - last).total_seconds() / 60 if last else 10 ** 9
        if gap < COURSE_RETRY_MIN:
            continue
        base = (0 if k in ledger.get("errors", {}) else 1, -gap)
        wgt = _match_weight(c.get("name", ""), priority) if priority else None
        if priority and wgt is not None:
            if wgt == 0:
                continue                      # 显式禁用
            out.append((-wgt, *base, c))      # 权重降序（-wgt 小者先）
        elif priority:
            listed.append((10 ** 9, *base, c))  # 未列出 → 排尾，原规则
        else:
            listed.append((0, *base, c))
    ordered = out + listed
    ordered.sort(key=lambda t: t[:len(t) - 1])
    selected = [t[-1] for t in ordered]
    selected.sort(key=lambda c: not is_new(c, ledger))
    return selected



def daytime(now: datetime) -> bool:
    local = now.astimezone(CST)
    return MORNING_START <= (local.hour, local.minute) < NIGHT_START


def is_new(course, ledger):
    key = course['cid'] + course['clazz']
    return key not in ledger.get('last_try', {}) and key not in ledger.get('progress', {})


def on_actions():
    return (os.getenv('GITHUB_ACTIONS') == 'true'
            and os.getenv('CX_RUNNER_KIND') == 'github-hosted'
            and os.getenv('GITHUB_REPOSITORY', '').lower() == 'jiuyuan233/cx-auto'
            and os.getenv('GITHUB_EVENT_NAME') in ('workflow_dispatch', 'schedule'))


def platform_allowed(now):
    return on_actions() and daytime(now)


def discovery_only():
    return on_actions() and os.getenv('DISCOVERY_ONLY', '').lower() == 'true' and os.getenv('GITHUB_EVENT_NAME') == 'schedule'


def admission(now, ledger):
    # 新课巡检不启动普通班次，不能改变 last_tick。夜间检查始终优先。
    if not on_actions():
        return '仅允许仓库的 GitHub 托管 Actions 执行课程任务，本地已禁用'
    return gate(now, {} if discovery_only() else ledger, force_enabled())


def execution_cutoff(now):
    if not on_actions():
        return now.timestamp()
    deadline = shift_deadline(now)
    if discovery_only():
        deadline = min(deadline, now.timestamp() + 12 * 60)
    return deadline


if __name__ == '__main__':
    reason = admission(datetime.now(CST), load_ledger())
    print(reason or '门禁通过，启动前再次检查')
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf8') as out:
        print('allowed=' + ('false' if reason else 'true'), file=out)
