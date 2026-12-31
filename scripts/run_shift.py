"""日间班次独立监督进程。GitHub Linux runner 中同时约束 Python、驱动和浏览器。"""
from datetime import datetime
from pathlib import Path
import os
import signal
import subprocess
import sys
import time

from scheduler import CST, admission, execution_cutoff, load_ledger


POSIX = os.name == 'posix'


def supervise(check=False):
    now = datetime.now(CST)
    reason = admission(now, load_ledger())
    limit = execution_cutoff(now) - 10
    if reason or limit - time.time() <= 60:
        print(reason or '距截止时间不足 70 秒，跳过本次运行')
        return 0
    cmd = [sys.executable, '-u', '-c',
           'import sys;sys.path.insert(0,sys.argv[1]);import cx_watcher;cx_watcher.main()',
           str(Path(__file__).resolve().parent)]
    if check:
        cmd = [sys.executable, '-u', str(Path(__file__).with_name('check_courses.py'))]
    proc = subprocess.Popen(cmd, start_new_session=POSIX)
    try:
        return proc.wait(timeout=max(0, limit - time.time()))
    except subprocess.TimeoutExpired:
        print('班次到达截止时间，关闭课程进程及浏览器', flush=True)
        if POSIX:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'], timeout=6, check=False)
        proc.wait(timeout=5)
        return 0


if __name__ == '__main__':
    sys.exit(supervise('--check' in sys.argv))
