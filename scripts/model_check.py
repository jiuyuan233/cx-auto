"""一次性模型检测。仅用固定的合成题，不导入课程执行程序。"""
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

import requests
from expand_endpoints import OVH_BASE, OVH_MODELS, NIM_BASE, NIM_MODEL, EXCLUDE
from scheduler import CST, daytime


def candidates():
    home = Path('/tmp/ai-gw-home/settings.json')
    local = 'http://127.0.0.1:18900/v1'
    try:
        key = json.loads(home.read_text())['forwardKey']
        data = requests.get(local + '/models', headers={'Authorization': 'Bearer ' + key}, timeout=8).json()['data']
        for model in dict.fromkeys(item['id'] for item in data):
            if model not in EXCLUDE and re.fullmatch(r'[a-zA-Z0-9._:/~+-]{1,128}', model):
                yield 'dsh', local, key, model
    except (OSError, ValueError, KeyError, TypeError):
        print('网关清单不可用，继续检查直连模型')
    for model in OVH_MODELS:
        yield 'OVH', OVH_BASE, '', model
    if os.getenv('NVIDIA_NIM_API_KEY'):
        yield 'NIM', NIM_BASE, os.environ['NVIDIA_NIM_API_KEY'], NIM_MODEL


# 仅自编合成题，交错请求避免同一 OVH 模型短时间内重复调用。
SAMPLE = [
    ('若函数 f(x)=x²ln(x)，则 f 在 x=1 处的导数是多少？ A.0 B.1 C.2 D.3','B'),
    ('Choose the correct form: By the time we arrived, the train ___. A. leaves B. will leave C. has left D. had left','D'),
    ('空调房间在含湿量不变、气压不变时，干球温度上升，相对湿度如何变化？ A.降低 B.升高 C.不变 D.必为零','A'),
    ('某人系安全带后，车内提示音立即停止，此后更常系安全带。这种行为变化的机制是什么？ A.正惩罚 B.消退 C.负强化 D.正强化','C'),
    ('一批产品有3件合格、2件不合格。不放回随机抽2件，恰有1件不合格的概率是多少？ A.0.1 B.0.4 C.0.5 D.0.6','D'),
]
SHORTLIST = {'kilo-auto/free','particle-ai/particle-1:free','upstage/solar-mini-4-5-free',
             'Qwen3.8-27B','qwen3.6-35b-a3b','gpt-oss-20b',NIM_MODEL}


def probe(base, key, model, question='17+25 等于多少？ A.40 B.41 C.42 D.43', expected='C'):
    try:
        r = requests.post(base + '/chat/completions', headers={'Authorization':'Bearer '+key} if key else {},
            json={'model': model, 'temperature': 0, 'max_tokens': 500,
                  'messages':[{'role':'user','content':'只回复一个选项字母，不解释。'+question}]},
            timeout=(4,12), allow_redirects=False)
        if r.status_code != 200:
            return 'HTTP_' + str(r.status_code)
        text = (r.json()['choices'][0]['message'].get('content') or '').strip()
        if not text:
            return 'empty'
        if re.fullmatch(r'[A-Da-d]',text):
            return 'pass' if text.upper() == expected else 'incorrect'
        return 'format'
    except requests.Timeout:
        return 'timeout'
    except (OSError, ValueError, TypeError, AttributeError, IndexError, KeyError):
        return 'invalid'


def main():
    rows = []
    routes=list(candidates())
    compare = os.getenv('COMPARE_MODELS') == 'true'
    if compare:
        routes = [r for r in routes if r[3] in SHORTLIST]
    jobs = [(route, item) for item in (SAMPLE if compare else [()]) for route in routes]
    limited=set()
    for (provider, base, key, model), item in jobs:
        if model in limited:
            continue
        now = datetime.now(CST)
        if not daytime(now) or (now.hour,now.minute) >= (20,59):
            break
        start = time.monotonic()
        status = probe(base,key,model,*item)
        if status == "HTTP_429":
            limited.add(model)
        elapsed = round(time.monotonic()-start,2)
        rows.append((provider,model,status,elapsed))
        print(f'PROBE {provider} {model} {status} {elapsed}',flush=True)
        time.sleep(max(0, 6.1-elapsed))
    with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf8') as out:
        print('## 模型检测\n\n每行是一次合成题实测，未覆盖真实课程全部难度。\n',file=out)
        print('|来源|模型|结果|秒|\n|---|---|---|---:|',file=out)
        for provider,model,status,elapsed in rows:
            print(f'|{provider}|`{model}`|{status}|{elapsed}|',file=out)
    if not rows:
        raise SystemExit('没有检测结果')


if __name__ == '__main__':
    main()
