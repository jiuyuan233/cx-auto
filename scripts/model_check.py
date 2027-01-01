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


def probe(base, key, model):
    try:
        r = requests.post(base + '/chat/completions', headers={'Authorization':'Bearer '+key} if key else {},
            json={'model': model, 'temperature': 0, 'max_tokens': 500,
                  'messages':[{'role':'user','content':'只回复一个选项字母，不解释。17+25 等于多少？ A.40 B.41 C.42 D.43'}]},
            timeout=(4,12), allow_redirects=False)
        if r.status_code != 200:
            return 'HTTP_' + str(r.status_code)
        text = (r.json()['choices'][0]['message'].get('content') or '').strip()
        if not text:
            return 'empty'
        if re.fullmatch(r'[A-Da-d]',text):
            return 'pass' if text.upper() == 'C' else 'incorrect'
        return 'format'
    except requests.Timeout:
        return 'timeout'
    except (OSError, ValueError, TypeError, AttributeError, IndexError, KeyError):
        return 'invalid'


def main():
    rows = []
    for provider, base, key, model in candidates():
        now = datetime.now(CST)
        if not daytime(now) or (now.hour,now.minute) >= (20,59):
            break
        start = time.monotonic()
        status = probe(base,key,model)
        elapsed = round(time.monotonic()-start,2)
        rows.append((provider,model,status,elapsed))
        print(f'PROBE {provider} {model} {status} {elapsed}',flush=True)
        time.sleep(max(0, 6.1-elapsed))
    with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf8') as out:
        print('## 模型单题检测\n\n仅检查本轮是否能按格式答对合成题，不代表准确率。\n',file=out)
        print('|来源|模型|结果|秒|\n|---|---|---|---:|',file=out)
        for provider,model,status,elapsed in rows:
            print(f'|{provider}|`{model}`|{status}|{elapsed}|',file=out)
    if not rows:
        raise SystemExit('没有检测结果')


if __name__ == '__main__':
    main()
