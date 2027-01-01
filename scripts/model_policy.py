"""模型选择与调用预算。只记录来源、模型和耗时，不记录密钥或课程正文。"""
from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
import json
import os
import time

CONFIG = Path(__file__).resolve().parents[1] / 'data' / 'ai_models.json'


def source(base):
    host = urlsplit(base).hostname
    if host in ('localhost', '127.0.0.1'):
        return 'dsh'
    if host == 'oai.endpoints.kepler.ai.cloud.ovh.net':
        return 'OVH'
    if host == 'integrate.api.nvidia.com':
        return 'NIM'
    return 'custom'


def label(endpoint):
    return source(endpoint[0]) + '/' + endpoint[2]


def settings():
    data = json.loads(CONFIG.read_text(encoding='utf8'))
    for name in ('preferred', 'disabled', 'only'):
        if not isinstance(data[name], list) or not all(isinstance(v,str) and v.strip() for v in data[name]):
            raise ValueError('模型名单错误：' + name)
    for name in ('question_attempts','question_seconds','quiz_seconds','quiz_requests'):
        if type(data.get(name)) is not int or data[name] < 1:
            raise ValueError('模型预算必须为正整数：'+name)
    return data


def rank(endpoints, config, stats):
    """非空 only 为严格白名单，disabled 优先。相同模型重复配置只试一次。"""
    allowed = set(config['only'])
    disabled = set(config['disabled'])
    unique = {}
    for endpoint in endpoints:
        key = label(endpoint)
        if key not in disabled and (not allowed or key in allowed):
            unique.setdefault(key, endpoint)
    order = config['only'] or config['preferred']
    def priority(key):
        if key in order:
            return (0, order.index(key))
        if key.startswith('NIM/'):
            return (2, 0)
        return (1, -stats.get(key, {}).get('ok', 0))
    return [unique[k] for k in sorted(unique, key=priority)]


class ModelBudget:
    def __init__(self, config):
        self.config = config
        self.stats = defaultdict(Counter)
        self.next_try = {}
        self.deadline = float('inf')
        self.left = None

    @contextmanager
    def quiz(self, shift_end):
        old = self.deadline, self.left
        self.deadline = min(time.time()+max(10,min(300,int(self.config['quiz_seconds']))),shift_end-40)
        self.left = max(1,min(80,int(self.config['quiz_requests'])))
        try:
            yield self
        finally:
            self.deadline, self.left = old

    def exhausted(self):
        return self.left == 0 or time.time() >= self.deadline

    def candidates(self, endpoints, frozen):
        now = time.monotonic()
        return [e for e in rank(endpoints,self.config,self.stats)
                if self.next_try.get(label(e),0) <= now and not frozen(e)]

    def start(self, endpoint):
        key = label(endpoint)
        if self.left is not None:
            self.left -= 1
        self.stats[key]['attempts'] += 1
        if source(endpoint[0]) == 'OVH':
            self.next_try[key] = time.monotonic()+30.1
        return time.monotonic()

    def record(self, endpoint, start, outcome):
        key = label(endpoint)
        elapsed = time.monotonic()-start
        self.stats[key][outcome] += 1
        self.stats[key]['ms'] += round(1000*elapsed)
        if outcome in ('format','empty','invalid','HTTP400','HTTP401','HTTP403','HTTP404'):
            self.next_try[key] = max(self.next_try.get(key,0), time.monotonic()+120)
        print(f'  AI {key} {outcome} {elapsed:.2f}s', flush=True)

    def summary(self):
        lines = ['## 本班模型调用','', '| 模型 | 请求 | 格式通过 | 限流 | 平均秒 |', '|---|---:|---:|---:|---:|']
        for key, stat in self.stats.items():
            n = stat['attempts']
            if n:
                lines.append(f"| `{key}` | {n} | {stat['ok']} | {stat['HTTP429']} | {stat['ms']/n/1000:.2f} |")
        if len(lines)>4 and os.getenv('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf8') as f:
                print('\n'.join(lines),file=f)
