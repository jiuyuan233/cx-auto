# -*- coding: utf-8 -*-
"""relay_rest.py — 接力器休息 20-35 分钟（随机），分段 sleep 打日志防假死。"""
import random
import time
from datetime import datetime

rest = random.randint(20, 35)
print(f"[{datetime.now():%H:%M:%S}] 接力器休息 {rest} 分钟", flush=True)
total = rest * 60
step = 60
done = 0
while done < total:
    time.sleep(min(step, total - done))
    done += min(step, total - done)
    print(f"  rested {done // 60}/{rest} min", flush=True)
print(f"[{datetime.now():%H:%M:%S}] 休息结束", flush=True)