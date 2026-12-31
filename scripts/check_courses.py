"""安装浏览器前检查时段。仅日间巡检需要额外读取课程列表。"""
from datetime import datetime
import os
from scheduler import (CST, admission, discovery_only, execution_cutoff, is_new,
                       load_ledger, load_priority, pick_courses)


def proceed():
    now = datetime.now(CST)
    ledger = load_ledger()
    if admission(now, ledger) or execution_cutoff(now) - now.timestamp() < 100:
        return False
    if not discovery_only():
        return True
    from cx_watcher import build_session, list_courses
    with build_session(os.environ['CX_PHONE'], os.environ['CX_PASSWORD']) as session:
        courses = list_courses(session)
    if not courses:
        raise RuntimeError('课程清单为空，请核对平台登录状态')
    found = [c for c in pick_courses(ledger, courses, now, load_priority()) if is_new(c, ledger)]
    print(f'日间巡检共 {len(courses)} 个班级，新班级 {len(found)} 个')
    return bool(found) and not admission(datetime.now(CST), ledger)


if __name__ == '__main__':
    result = proceed()
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf8') as out:
        print('proceed=' + ('true' if result else 'false'), file=out)
