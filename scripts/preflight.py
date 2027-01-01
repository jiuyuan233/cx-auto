"""课程工作流预检。先查北京时间，再查同一工作流；不使用学校凭据。"""
from datetime import datetime
import json
import os
import subprocess
import time

from scheduler import CST, admission, load_ledger


MAX_QUEUE_SECONDS = 180


def github_get(path):
    result = subprocess.run(['gh', 'api', 'repos/' + os.environ['GITHUB_REPOSITORY'] + path],
                            check=True, capture_output=True, timeout=20, text=True, encoding='utf8')
    return json.loads(result.stdout)


def occupied(current_id, get=github_get):
    # 两个预检同时到达时按运行编号决胜，避免双方互相跳过。
    rows = get('/actions/workflows/cx-watch.yml/runs?per_page=100')['workflow_runs']
    for row in rows:
        other = int(row['id'])
        if other == current_id or row['status'] == 'completed':
            continue
        if other < current_id:
            return other
        # 旧班次重跑或延迟时，编号更大的执行任务可能早就已启动。
        jobs = get(f'/actions/runs/{other}/jobs?filter=latest')['jobs']
        if any(job['name'] == 'watch' and job['status'] != 'completed' for job in jobs):
            return other
    return None


def decide(now, ledger, current_id, check=occupied):
    reason = admission(now, ledger)
    if reason:
        return reason
    try:
        other = check(current_id)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return '无法确认其他课程任务状态，本次不启动'
    if other:
        return f'已有课程运行 {other} 正在执行或准备中，本次跳过，不排队补跑'
    return None


def after_lock(now, ledger, issued):
    reason = admission(now, ledger)
    if reason:
        return reason
    try:
        age = now.timestamp() - int(issued)
    except (TypeError, ValueError):
        return '未收到有效预检时间，跳过本次任务'
    if not -10 <= age <= MAX_QUEUE_SECONDS:
        return '预检已过期，跳过积压任务'
    return None


if __name__ == '__main__':
    now = datetime.now(CST)
    if 'PREFLIGHT_ISSUED' in os.environ:
        reason = after_lock(now, load_ledger(), os.environ['PREFLIGHT_ISSUED'])
    else:
        reason = decide(now, load_ledger(), int(os.environ['GITHUB_RUN_ID']))
    print(reason or '通过日间与单任务检查')
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf8') as out:
        print('allowed=' + ('false' if reason else 'true'), file=out)
        print('issued=' + str(int(time.time())), file=out)
