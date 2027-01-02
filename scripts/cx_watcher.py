# -*- coding: utf-8 -*-
"""cx_watcher.py — 超星学习通挂机刷课引擎（协议实现）。

机制：心跳由超星页面自身前端 JS 上报，本模块只负责打开章节学习页、
让 <video> 保持 playing（正常速度），时长自然
入账——不自造心跳协议。

页面结构（协议事实）：
- 章节 DOM：.chapter_item[title=xxx]，完成状态看同块内 .catalog_state
  是否含 icon_yiwanc（已完）；未完成节点 onclick="toOld(cid,knowledgeid,...)"
- 点节点 → knowledge/cards 卡片页 iframe → 深层 iframe：video 在
  ananas/modules/video 内 <video> 元素；章节测验在 work iframe，题目根 .TiMu
- 每次点节点后 iframe 全部重建，必须重新枚举 frames（Frame detached）

答题选择器（依据 ocs.user.js）：
- 题干 .Zy_TItle .clearfix / .firstUlList / .secondUlList
- 选项可点击元素为 ul li 本地实证（label 超时）；题型 input[id^="answertype"]
- 题型映射：0=单选 1=多选 3=判断 2=填空；缺编号时读题干标签
- 弹题 .ans-videoquiz-opt label
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from model_policy import ModelBudget, settings, label, source
from chapter_ui import document_viewer, empty_catalog, open_node, work_blocker
from course_cards import navigation_changed, wait_for_chapter, card_pages, media_cards, play_media, chapter_wrapper
from html import unescape
import base64
import hashlib
import json
import os
import re

import sys
import time
from datetime import datetime
from urllib.parse import parse_qs

import requests
from playwright.sync_api import Frame, Page, sync_playwright

from quiz_ui import (chapter_quiz, editors, fill_text, find_works, has_receipt, options, question_info,
                     quiz_diagnostic, reading_parts, select_options, submit_button, submit_quiz)
from scheduler import (CST, ensure_priority_file, force_enabled, admission, execution_cutoff,
                       discovery_only, is_new, platform_allowed, on_actions,
                       load_ledger, load_priority, pick_courses,
                       save_ledger)

AES_KEY = b"u2oh6Vu^HWe4_AES"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36")

PUSH_FILE = "/tmp/push-message.txt" if on_actions() else os.devnull
VIDEO_MAX_SEC = int(os.environ.get("VIDEO_MAX_SEC", "0"))  # 默认只受班次截止和停滞检查限制
SHIFT_END = float("inf")
MODELS = ModelBudget(settings())


def log(msg: str) -> None:
    print(f"[{datetime.now(CST):%H:%M:%S}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# 登录
# ---------------------------------------------------------------------------
def aes_encrypt(plain: str) -> str:
    from Crypto.Cipher import AES
    from Crypto.Util.Padding import pad
    cipher = AES.new(AES_KEY, AES.MODE_CBC, AES_KEY)
    return base64.b64encode(cipher.encrypt(pad(plain.encode("utf-8"), 16))).decode()


def build_session(username: str, password: str) -> requests.Session:
    if not platform_allowed(datetime.now(CST)):
        raise RuntimeError('非云端日间班次，禁止登录')
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
    s.get("https://passport2.huuc.edu.cn/login", params={"fid": "12"}, timeout=30)
    if not platform_allowed(datetime.now(CST)):
        raise RuntimeError('非云端日间班次，取消登录')
    r = s.post(
        "https://passport2.huuc.edu.cn/fanyalogin",
        data={"fid": "12", "uname": aes_encrypt(username),
              "password": aes_encrypt(password), "t": "true",
              "refer": "https://dzi.huuc.edu.cn/space/index?ws=1",
              "forbidotherlogin": "0", "validate": "", "doubleFactorLogin": "0",
              "independentId": "0", "independentNameId": "0"},
        headers={"X-Requested-With": "XMLHttpRequest",
                 "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
        timeout=30)
    data = r.json()
    if data.get("status") is not True:
        raise RuntimeError(f"登录失败: {data.get('msg')}")
    log("登录成功")
    return s


def cookies_for_browser(session: requests.Session) -> list[dict]:
    """requests jar → playwright cookies，域归一化（quiz_browser.py:33 同款）。"""
    by_name: dict[str, dict] = {}
    for c in session.cookies:
        dom = (c.domain or "").lstrip(".")
        if dom.endswith("huuc.edu.cn"):
            by_name[c.name] = {"name": c.name, "value": c.value or "",
                               "domain": ".huuc.edu.cn", "path": c.path or "/"}
        elif dom.endswith("chaoxing.com"):
            by_name[f"cx.{c.name}"] = {"name": c.name, "value": c.value or "",
                                       "domain": ".chaoxing.com",
                                       "path": c.path or "/"}
    return list(by_name.values())


def list_courses(session: requests.Session) -> list[dict]:
    out, seen = [], set()
    start = 0
    while time.time() < SHIFT_END:
        if not platform_allowed(datetime.now(CST)):
            raise RuntimeError('非云端日间班次，禁止访问课程列表')
        response = session.get('https://mooc2-ans.huuc.edu.cn/visit/courses/list',
                               params={'v':'1','rss':'1','start':str(start),'size':'100'}, timeout=20)
        response.raise_for_status()
        html = response.text
        before = len(out)
        for m in re.finditer(r"stucoursemiddle\?([^\"'\s>]+)", html):
            q = {k: v[0] for k, v in parse_qs(unescape(m.group(1))).items()}
            cid, clazz, cpi = q.get("courseid"), q.get("clazzid"), q.get("cpi")
            if not (cid and clazz and cpi) or (cid, clazz) in seen:
                continue
            seen.add((cid, clazz))
            nm = re.search(r'class="course-name[^"]*"[^>]*title="([^"]*)"',
                           html[m.end():m.end() + 2500])
            out.append({"cid": cid, "clazz": clazz, "cpi": cpi,
                        "name": unescape(nm.group(1)).strip() if nm else "?"})
        if not html.strip() or len(out) == before:
            break
        if len(out) - before < 100 and not re.search(r'(?:hasMore|hasNext)["\s:=]+true', html, re.I):
            break
        start += len(out) - before
    return out


def course_stu_url(session: requests.Session, c: dict) -> str:
    """stucoursemiddle 302 落地 URL（enc 现铸，每次现取）。偶发限流重试。"""
    last = None
    for i in range(3):
        if not platform_allowed(datetime.now(CST)):
            raise RuntimeError("非云端日间班次，禁止访问课程")
        try:
            r = session.get("https://mooc1.huuc.edu.cn/visit/stucoursemiddle",
                            params={"courseid": c["cid"], "clazzid": c["clazz"],
                                    "cpi": c["cpi"], "ismooc2": "1", "ut": "s",
                                    "redirect": "1"},
                            timeout=40, allow_redirects=True)
            if "mycourse/stu" in r.url:
                return r.url
            last = RuntimeError(f"302 落地异常: {r.url[:100]}")
        except requests.RequestException as e:
            last = e
        log(f"  stucoursemiddle 第{i + 1}次失败: {str(last)[:60]}，{5 * (i + 1)}s 后重试")
        time.sleep(5 * (i + 1))
    raise last


# ---------------------------------------------------------------------------
# 页面级工具
# ---------------------------------------------------------------------------
def goto_chapter_tree(page: Page) -> Frame:
    """打开 stu 页 → 点「章节」→ 返回章节树所在 frame。"""
    try:
        page.locator("a:has-text('章节')").first.click(timeout=8000)
    except Exception:
        pass  # 部分课程默认就在章节页
    for _ in range(24):
        page.wait_for_timeout(500)
        for f in page.frames:
            try:
                if f.locator('.chapter_item').count():
                    page.wait_for_timeout(1000)
                    return f
            except Exception:
                continue
        if empty_catalog(page):
            return None
    return None


def parse_progress(tree: Frame) -> tuple[int, int] | None:
    """章节树头部「已完成任务点: x/y」；数字被 <span> 隔开，先剥标签再匹配。"""
    text = re.sub(r"<[^>]+>", "", tree.content())
    m = re.search(r"已完成任务点[:：]?\s*(\d+)\s*/\s*(\d+)", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def unfinished_nodes(tree: Frame) -> list[dict]:
    """章节树里未完成节点（同块内无 icon_yiwanc）。"""
    return tree.locator('.chapter_item[id^=cur]').evaluate_all(r"""els => els
        .filter(e => /^cur[0-9]+$/.test(e.id) && !e.querySelector('.icon_yiwanc'))
        .map(e => ({kid: e.id.slice(3), title: e.title || e.innerText.trim().slice(0,60),
             ...(e.querySelector('.catalog_task')?.innerText.trim() === '0' ? {visit_only:true} : {})}))""")


# ---------------------------------------------------------------------------
# AI 客户端（OpenAI 兼容，dsh-our-free-model 本地网关）
# ---------------------------------------------------------------------------
def ai_endpoints() -> list[tuple[str, str, str]]:
    """AI 端点列表（顺序即优先级）。AI_ENDPOINTS 格式：base|key|model，
    多端点用 ; 分隔；未设置时回退旧单端点变量 AI_BASE_URL / AI_API_KEY /
    AI_MODEL。NIM 个人 key 端点由 expand_endpoints 排在
    链尾作保底——公共池（dsh/OVH）活着时不消耗个人额度。"""
    spec = os.environ.get("AI_ENDPOINTS", "")
    eps: list[tuple[str, str, str]] = []
    for chunk in filter(None, (c.strip() for c in spec.split(";"))):
        parts = (chunk.split("|") + ["", "", ""])[:3]
        eps.append((parts[0], parts[1], parts[2]))
    if eps:
        return eps
    return [(os.environ.get("AI_BASE_URL", "http://127.0.0.1:18900/v1"),
             os.environ.get("AI_API_KEY", "local"),
             os.environ.get("AI_MODEL", "gpt-4o-mini"))]


# ---------------------------------------------------------------------------
# AI 调用控制：熔断 / 个人端点日配额 / 答案缓存
# ---------------------------------------------------------------------------
# 个人 key 端点日配额（保底额度防失控保险丝）：跨班经账本 nim_usage 持久化
AI_PERSONAL_QUOTA = {
    "integrate.api.nvidia.com": int(os.environ.get("NIM_DAILY_LIMIT", "200")),
}
AI_PERSONAL_USAGE = {"date": "", "count": 0}

# 答案缓存：同题（跨班重复出现的测验题）零消耗；仅本次进程使用
AI_ANS_CACHE: dict[str, str] = {}
AI_CACHE_MAX = 800
_LAST_PERSONAL_REQUEST = None


def _pace_personal(base: str) -> None:
    """个人 API 调用按请求起始时间至少间隔 6.1 秒，包括失败重试。"""
    global _LAST_PERSONAL_REQUEST
    if any(host in base for host in AI_PERSONAL_QUOTA):
        if _LAST_PERSONAL_REQUEST is not None:
            remaining = 6.1 - (time.monotonic() - _LAST_PERSONAL_REQUEST)
            if remaining > 0:
                time.sleep(remaining)
        _LAST_PERSONAL_REQUEST = time.monotonic()


# 429 首次即退避；超时立即冷却 20 分钟；其他错误连续 3 次才冷却。
AI_FAIL_BREAKS: dict[str, list] = {}      # "base|model" → [连续失败数, 冷冻截止ts]
AI_BREAK_N = 3
AI_BREAK_QUOTA_SECS = 600                 # 429 首次即冷却，遵守更长的 Retry-After
AI_BREAK_TIMEOUT_SECS = 1200              # timeout 型：1 次熔断 20 分钟


def _ep_id(base: str, model: str) -> str:
    return f"{base}|{model}"


def _ep_frozen(ep: str) -> bool:
    st = AI_FAIL_BREAKS.get(ep)
    return bool(st and len(st) == 2 and st[1] > time.time())


def _ep_fail(ep: str, kind: str = "other") -> None:
    st = AI_FAIL_BREAKS.get(ep) or [0, 0.0]
    st[0] = int(st[0]) + 1
    if kind == 'quota':
        AI_FAIL_BREAKS[ep] = [0, time.time() + AI_BREAK_QUOTA_SECS]
        log('  AI 端点返回 429，暂停该模型 10 分钟')
    elif kind == "timeout":
        AI_FAIL_BREAKS[ep] = [0, time.time() + AI_BREAK_TIMEOUT_SECS]
        log(f"  AI 熔断 {ep.split('/v1')[0].split('//')[-1]}×{ep.split('|')[-1]} "
            f"20 分钟（读超时 1 次即熔断）")
    elif st[0] >= AI_BREAK_N:
        AI_FAIL_BREAKS[ep] = [0, time.time() + AI_BREAK_QUOTA_SECS]
        log(f"  AI 熔断 {ep.split('/v1')[0].split('//')[-1]}×{ep.split('|')[-1]} "
            f"10 分钟（连续 {AI_BREAK_N} 次 {kind} 型失败）")
    else:
        AI_FAIL_BREAKS[ep] = st


def _ep_ok(ep: str) -> None:
    AI_FAIL_BREAKS.pop(ep, None)


def _classify_fail(r, e: Exception) -> str:
    """失败分级：timeout / quota(429) / other。"""
    if r is not None and getattr(r, "status_code", 0) == 429:
        return "quota"
    if "timed out" in str(e).lower() or "timeout" in str(e).lower():
        return "timeout"
    return "other"


def _personal_allow(base: str, now: datetime) -> bool:
    for host, limit in AI_PERSONAL_QUOTA.items():
        if host in base:
            today = f"{now:%F}"
            if AI_PERSONAL_USAGE["date"] != today:
                AI_PERSONAL_USAGE.update(date=today, count=0)
            if AI_PERSONAL_USAGE["count"] >= limit:
                return False
            return True
    return True


def _personal_charge(base: str, now: datetime) -> None:
    for host in AI_PERSONAL_QUOTA:
        if host in base:
            today = f"{now:%F}"
            if AI_PERSONAL_USAGE["date"] != today:
                AI_PERSONAL_USAGE.update(date=today, count=0)
            AI_PERSONAL_USAGE["count"] = int(AI_PERSONAL_USAGE["count"]) + 1
            return


def _cache_key(question: str, options: list[str], kind: str) -> str:
    # 旧缓存包含推理片段，使用新版本键，避免把旧值当作填空/简答正文。
    raw = "final-v2|" + question + "|" + "|".join(options) + "|" + kind
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def final_text(content):
    if isinstance(content, list):
        content = ''.join(x['text'] for x in content if isinstance(x,dict)
                          and x.get('type') in ('text','output_text') and isinstance(x.get('text'),str))
    if not isinstance(content,str):
        return ''
    text = re.sub(r'<think>.*?</think>', '', content, flags=re.S|re.I).strip()
    return '' if re.search(r'</?think>', text, re.I) else text


def ai_answer(question: str, options: list[str], kind: str = "choice", *,
              blanks: int = 0) -> str | None:
    """返回答案文本；多端点按序 failover，全部失败返回 None。
    kind：choice/single/multiple=选择/判断（带选项）；blank=填空（答案精确、多空用 | 分隔）；
    short=简答（2-3 句）。缓存命中直接返回（同题零消耗）；连续失败端点
    熔断跳过；NIM 个人 key 端点受日配额保险丝保护。"""
    def usable(text: str) -> bool:
        if options:
            picks = match_options(text, options)
            return bool(picks) and (kind != "single" or len(picks) == 1)
        if blanks:
            parts = [part.strip() for part in text.split("|")]
            return len(parts) == blanks and all(parts)
        return True

    ck = _cache_key(question, options, kind)
    hit = AI_ANS_CACHE.get(ck)
    if hit and not usable(hit):
        AI_ANS_CACHE.pop(ck, None)
        hit = None
    if hit:
        log("  AI 缓存命中（同题零消耗）")
        return hit
    if options:
        opts = "\n".join(f"{chr(65 + i)}. {o}" for i, o in enumerate(options))
        prompt = (f"回答以下题目。只输出答案字母（多选用逗号分隔，如 A,C）；"
                  f"若是判断题输出选项原文。\n题目：{question}\n{opts}")
    elif kind == "blank":
        prompt = (f"以下是填空题。直接给出空缺处最准确的答案，只输出答案本身，"
                  f"不要句号和解释；若题干有多个空，按顺序用竖线 | 分隔。\n题目：{question}")
    else:
        prompt = (f"用 2-3 句话简短回答以下简答题，内容通顺合理即可，"
                  f"不要输出字母选项。\n题目：{question}")
    now = datetime.now(CST)
    if MODELS.exhausted():
        return None
    stop = min(SHIFT_END-40, MODELS.deadline,
               time.time()+max(5,min(90,int(MODELS.config['question_seconds']))))
    choices = MODELS.candidates(ai_endpoints(),lambda e: _ep_frozen(_ep_id(e[0], e[2])))
    choices = [e for e in choices if _personal_allow(e[0],now)]
    limit = max(1,min(8,int(MODELS.config['question_attempts'])))
    # 用户没有限定模型时，为直连保底留一个尝试位置。
    if len(choices)>limit and not MODELS.config['only'] and limit>1:
        backup = next((e for e in choices[limit:] if source(e[0])=='NIM'),None)
        if backup and not any(source(e[0])=='NIM' for e in choices[:limit]):
            choices[limit-1] = backup
    for endpoint in choices[:limit]:
        if MODELS.exhausted() or time.time()+1 >= stop:
            break
        base,key,model = endpoint
        ep = _ep_id(base,model)
        _pace_personal(base)
        remain = stop-time.time()
        if remain < 1:
            break
        started = MODELS.start(endpoint)
        _personal_charge(base, now)
        r = None
        try:
            headers = {'Authorization':f'Bearer {key}'} if key else {}
            timeout = requests.adapters.TimeoutSauce(total=min(13,remain),connect=min(4,remain),read=min(12,remain))
            r = requests.post(f'{base}/chat/completions', timeout=timeout, json={
                'model':model, 'messages':[{'role':'user','content':prompt}],
                'temperature':0, 'max_tokens':1536}, headers=headers)
            status = getattr(r,'status_code',200)
            if isinstance(status,int) and status != 200:
                _ep_fail(ep, 'quota' if status == 429 else 'other')
                if status == 429:
                    retry = str(r.headers.get('Retry-After',''))
                    if retry.isdecimal():
                        AI_FAIL_BREAKS[ep][1] = max(AI_FAIL_BREAKS[ep][1],time.time()+int(retry))
                MODELS.record(endpoint,started,f'HTTP{status}')
                continue
            choice = r.json()['choices'][0]
            if choice.get('finish_reason') in ('length','content_filter'):
                MODELS.record(endpoint,started,'invalid')
                log('  模型输出截断或受限，尝试下一入口')
                continue
            text = final_text(choice['message'].get('content'))
            if not text or not usable(text):
                _ep_fail(ep)
                MODELS.record(endpoint,started,'format' if text else 'empty')
                continue
            _ep_ok(ep)
            MODELS.record(endpoint,started,'ok')
            AI_ANS_CACHE[ck] = text
            while len(AI_ANS_CACHE) > AI_CACHE_MAX:
                AI_ANS_CACHE.pop(next(iter(AI_ANS_CACHE)))
            return text
        except Exception as exc:
            failure = 'timeout' if isinstance(exc,requests.Timeout) else _classify_fail(r,exc)
            _ep_fail(ep,failure)
            MODELS.record(endpoint,started,'timeout' if failure=='timeout' else 'invalid')
    log('  本题没有可用答案，停止尝试，保留待办')
    return None


def match_options(answer: str, options: list[str]) -> list[int]:
    """仅接受确定的字母组合或选项原文，不从推理片段里猜答案。"""
    ans = re.sub(r"^(?:正确)?答案\s*(?:是|为|[:：])?\s*", "", answer.replace("**", "").strip())
    ans = ans.strip(" \t\n。.")
    if not ans:
        return []
    if ans in options:
        return [options.index(ans)]
    if re.fullmatch(r"[A-Za-z](?:[\s,，、;；]*[A-Za-z])*", ans):
        picks = [ord(ch) - 65 for ch in re.findall("[A-Z]", ans.upper())]
        if len(set(picks)) == len(picks) and max(picks) < len(options):
            return picks
    for group in (("对", "正确", "√", "是", "true"), ("错", "错误", "×", "否", "false")):
        if ans.lower() in group:
            return [i for i, o in enumerate(options) if o.lower() in group]
    return []


def solve_quiz(page: Page, frame: Frame) -> bool:
    """仅全卷填写后交卷；返回值只代表页面已确认，不代表尝试次数。"""
    if not chapter_quiz(frame):
        return False
    timu = frame.locator(".TiMu:visible")
    n = timu.count()
    if not n:
        return False
    # 只读结果页也有 .TiMu 和题干。等待异步按钮，没入口就不再请求 AI。
    if has_receipt(frame):
        log("  测验页已有完成标记，跳过，不重复提交")
        return False
    for _ in range(8):
        if submit_button(frame, allow_disabled=True) is not None:
            break
        page.wait_for_timeout(400)
    else:
        log(f"  发现 {n} 题但无可用提交入口（可能是只读页），未作答。{quiz_diagnostic(frame)}")
        return False
    log(f"  章节测验：{n} 题")
    filled = 0
    for i in range(n):
        if filled != i or MODELS.exhausted():
            log('  本卷存在未完成题或已到请求上限，跳过其余题目，不交卷')
            break
        if time.time() + 40 >= SHIFT_END:
            return False
        q = timu.nth(i)
        try:
            title, kind = question_info(q)
            log(f"  Q{i+1}[{kind}]")
            if not title or kind == "?":
                log("  未识别题干或题型")
                continue
            if kind in ("single", "multiple", "judgement", "reading"):
                parts = reading_parts(q, title) if kind == "reading" else [(q, title, kind)]
                if not parts:
                    log("  阅读理解子题缺失或题型未支持")
                    continue
                if kind == "reading":
                    log(f"  阅读理解含 {len(parts)} 道子题")
                answered = 0
                for part, prompt, subkind in parts:
                    if MODELS.exhausted():
                        break
                    rows, opts = options(part)
                    if len(opts) < 2:
                        log("  未找到足够的可选项")
                        continue
                    multiple = subkind == "multiple"
                    ans = ai_answer(prompt, opts, kind="multiple" if multiple else "single")
                    picks = match_options(ans, opts) if ans else []
                    if not select_options(page, rows, picks, multiple):
                        break
                    answered += 1
                if answered != len(parts):
                    log(f"  已确认选项 {answered}/{len(parts)}，其余未匹配或回读失败")
                    continue
            else:
                fields = editors(q)
                if not fields:
                    log("  未发现可编辑的答案框")
                    continue
                prompt = title
                if len(fields) > 1:
                    prompt += f"\n共 {len(fields)} 空，必须按顺序输出 {len(fields)} 个答案，以 | 分隔。"
                is_blank = kind == "blank" or len(fields) > 1
                ans = ai_answer(prompt, [], kind="blank" if is_blank else "short",
                                blanks=len(fields) if is_blank else 0)
                if not ans or not fill_text(q, fields, ans):
                    log(f"  填写不完整或回读失败（答案框 {len(fields)} 个）")
                    continue
            filled += 1
        except Exception as e:
            log(f"  Q{i+1} 填写失败: {str(e)[:80]}")
    if filled != n or timu.count() != n or time.time()+40 >= SHIFT_END:
        log(f"  测验未交：填 {filled} 跳 {n-filled}，未全部答完或题目已变化")
        return False
    try:
        submitted = submit_quiz(page, frame)
    except Exception as e:
        log(f"  交卷操作异常: {str(e)[:80]}")
        submitted = False
    if submitted:
        log(f"  测验完成: 填 {filled} 跳 0，页面已确认提交")
    else:
        log(f"  测验填 {filled} 题，提交结果未确认，不计完成，本轮不重复交卷")
    return submitted


def scan_task_frames(page: Page):
    cards = media_cards(page)
    return cards['video'], find_works(page.frames), cards['pdf']


def solve_node_quizzes(page: Page, deadline_ts: float) -> tuple[int, int]:
    """按作业编号处理每份测验；提交会重建 iframe，每份操作前重新定位。"""
    # 实测每个 work 包装页只有一份作业，等待各自加载完成后再确定名单。
    for _ in range(8):
        wrappers = [f for f in page.frames if chapter_wrapper(f)]
        ready = 0
        for wrapper in wrappers:
            try:
                if any('selectWorkQuestionYiPiYue' in f.url or work_blocker(f) or
                       (f.locator('.TiMu:visible').count() and
                        (has_receipt(f) or submit_button(f, allow_disabled=True) is not None))
                       for f in wrapper.child_frames):
                    ready += 1
            except Exception:
                continue  # frame 正在导航
        if time.time() >= deadline_ts or ready == len(wrappers):
            break
        page.wait_for_timeout(500)
    works = find_works(page.frames)
    if ready < len(wrappers):
        log(f"  {len(wrappers) - ready} 份测验尚未显示可答控件或批阅结果")
    if works:
        log(f"  本节点发现 {len(works)} 份可答测验")
    confirmed = 0
    for index, key in enumerate(works, 1):
        if time.time() >= deadline_ts:
            break
        try:
            current = find_works(page.frames).get(key)
            if current is None:
                page.wait_for_timeout(1200)
                current = find_works(page.frames).get(key)
            if current is None:
                log(f"  测验 {index} 已切换或不再可答，跳过")
                continue
            log(f"  处理测验 {index}/{len(works)}")
            with MODELS.quiz(deadline_ts):
                if solve_quiz(page, current):
                    confirmed += 1
        except Exception as exc:
            log(f"  测验 {index} 页面异常：{type(exc).__name__}，继续下一份")
    return confirmed, len(works)


def read_courseware(page: Page, frame: Frame, deadline_ts: float, issues=None) -> bool | str:
    """优先浏览实际文档 iframe，不能把外层工具栏当作课件。"""
    try:
        frame.frame_element().scroll_into_view_if_needed(timeout=3500)
        viewer, reason = document_viewer(page, frame, deadline_ts)
        if viewer is None:
            if time.time() >= deadline_ts:
                return 'budget'
            log(f'  课件：{reason}')
            if issues is not None:
                issues[reason] += 1
            return False
        pos = 0
        last_report = 0
        while time.time() < deadline_ts:
            info = viewer.evaluate("""y => {
                const roots = [document.scrollingElement || document.documentElement,
                    ...document.querySelectorAll('#viewerContainer,.pdfViewer,.reader-content,.scroll-container')];
                const doc = roots.filter(e=>e.clientHeight>0).sort((a,b)=>
                    (b.scrollHeight-b.clientHeight)-(a.scrollHeight-a.clientHeight))[0];
                if (!doc) return [0,0,0,0,0,false];
                doc.scrollTop = y;
                const content = !!document.querySelector('canvas,.page,.slide,article,[data-page-number],.pdfViewer');
                return [doc.scrollTop,doc.scrollHeight,doc.clientHeight,document.images.length,
                    [...document.images].filter(e=>e.complete && e.naturalWidth>0).length,content];
            }""", pos)
            top, height, viewport, images, loaded, content = info
            if not viewport or not height or (not images and not content):
                return False
            if time.time() - last_report > 60:
                log(f'  浏览文档 {min(100, round((top+viewport)*100/height))}% ，共 {images} 张图像')
                last_report = time.time()
            page.wait_for_timeout(1000)
            if top + viewport >= height - 2:
                remaining = viewer.evaluate("""() => Math.max(0,...[document.scrollingElement,
                    ...document.querySelectorAll('#viewerContainer,.pdfViewer,.reader-content,.scroll-container')]
                    .filter(e=>e && e.clientHeight>0).map(e=>e.scrollHeight-e.clientHeight))""")
                if remaining > top + 2:
                    pos = top + max(1, int(viewport * 0.9))
                    continue
                log(f'  课件已浏览到底，图像加载 {loaded}/{images}')
                page.wait_for_timeout(1800)
                return bool(loaded or not images)
            if pos and top <= pos - max(1, int(viewport * 0.9)):
                return False
            pos = top + max(1, int(viewport * 0.9))
        return 'budget'
    except Exception as exc:
        log(f'  文档查看器异常：{type(exc).__name__}')
        return False


def read_article(page, frame, deadline):
    """只浏览已显示的章节图文，不操作外链、调查表单或互动控件。"""
    frame.frame_element().scroll_into_view_if_needed(timeout=3500)
    candidates = [f for f in frame.child_frames if f.frame_element().is_visible()] + [frame]
    for viewer in candidates:
        if viewer.locator('form,textarea,[contenteditable=true],input[type=radio]').count():
            continue
        if not viewer.evaluate("""()=>document.body.innerText.trim().length >= 30 ||
                [...document.images].some(i=>i.naturalWidth > 250 && i.naturalHeight > 200)"""):
            continue
        previous = -1
        while time.time() < deadline:
            top, height, size = viewer.evaluate("""()=>{
                const d=document.scrollingElement;return [d.scrollTop,d.scrollHeight,d.clientHeight]
            }""")
            if not size or top <= previous:
                return False
            page.wait_for_timeout(1500)
            if top + size >= height - 2:
                return True
            previous = top
            viewer.evaluate('()=>window.scrollBy(0,Math.max(1,Math.floor(innerHeight*0.85)))')
        return 'budget'
    return False


def only_teacher_blocked(page):
    try:
        cards = [f for f in page.frames if '/knowledge/cards' in f.url]
        if not cards or not all(f.evaluate("() => document.readyState === 'complete'") for f in cards):
            return False
        wrappers = [f for f in page.frames if chapter_wrapper(f)]
        return bool(wrappers and not any(media_cards(page).values()) and all(
            wrapper.child_frames and all('doHomeWorkNew' in child.url and work_blocker(child) == '教师未创建完成该测验'
                                         for child in wrapper.child_frames) for wrapper in wrappers))
    except Exception:
        return False


def process_node(page, stat, deadline):
    if not platform_allowed(datetime.now(CST)):
        return
    only_unpublished = True
    unpublished = 0
    started = time.monotonic()
    pages_seen = 0
    pages_expected = 1
    for index, count in card_pages(page, deadline):
        if time.time() >= deadline:
            return
        pages_seen += 1
        pages_expected = max(pages_expected, count)
        before_audio = stat['issues']['独立音频（范围外，未播放）']
        cards = media_cards(page, stat['issues'])
        excluded_audio = stat['issues']['独立音频（范围外，未播放）'] - before_audio
        if excluded_audio:
            log(f'  本页有 {excluded_audio} 张未完成独立音频卡，已按范围跳过')
        page_has_media = any(cards.values())
        log(f"  页签 {index}/{count} 待处理视频 {len(cards['video'])}、文档 {len(cards['pdf'])}、图文 {len(cards['reading'])}")
        if any(cards.values()) or not any(chapter_wrapper(f) for f in page.frames):
            only_unpublished = False
        for kind in ('pdf', 'reading', 'video'):
            for frame in cards[kind]:
                if time.time() >= deadline:
                    return
                try:
                    if kind == 'pdf':
                        result = read_courseware(page, frame, deadline, stat['issues'])
                    elif kind == 'reading':
                        result = read_article(page, frame, deadline)
                    else:
                        result = play_media(page, frame, kind, deadline, VIDEO_MAX_SEC)
                except Exception as exc:
                    log(f'  {kind} 任务卡异常 {type(exc).__name__}，继续其余任务')
                    result = False
                if result == 'budget':
                    return
                if kind == 'video' and result:
                    log(f'  视频已结束，本节点累计 {time.monotonic()-started:.0f} 秒')
                if result:
                    stat[{'pdf':'materials','reading':'materials','video':'videos','audio':'audios'}[kind]] += 1
                else:
                    stat['issues'][{'video':'视频未播放完','pdf':'课件未读完','reading':'图文未读完'}[kind]] += 1
        for wrapper in [f for f in page.frames if chapter_wrapper(f)]:
            children = [f for f in wrapper.child_frames if 'doHomeWorkNew' in f.url]
            if not children:
                only_unpublished = False
            for f in children:
                label = work_blocker(f)
                if label == '教师未创建完成该测验':
                    unpublished += 1
                else:
                    only_unpublished = False
                if label:
                    log(f'  {label}，不调用模型、不交卷')
                    stat['issues'][label] += 1
        if only_unpublished and unpublished:
            log('  本页仅有未发布测验，直接跳过')
            continue
        confirmed, total = solve_node_quizzes(page, deadline)
        stat['quizzes'] += confirmed
        if total:
            only_unpublished = False
        if total > confirmed:
            stat['issues']['测验未确认'] += total - confirmed
        if not excluded_audio and not page_has_media and not total and not any(chapter_wrapper(f) for f in page.frames):
            log(f'  页签 {index}/{count} 无独立任务卡，已打开，完成状态以目录复核为准')
    if pages_seen < pages_expected:
        stat['issues']['分页未完整加载'] += 1
        log(f'  本节实际就绪 {pages_seen}/{pages_expected} 页，下班复核')
        return None
    return bool(only_unpublished and unpublished and time.time() < deadline)


def safe_error(exc):
    # 不输出 Playwright 调用栈中的完整地址、签名或页面文本。
    kind = type(exc).__name__
    if navigation_changed(exc):
        return kind + '（导航期间页面上下文已重建）'
    if 'has been closed' in str(exc):
        return kind + '（浏览器或页面关闭）'
    if 'strict mode violation' in str(exc):
        return kind + '（选择器匹配多个元素）'
    tb = exc.__traceback__
    while tb and tb.tb_next and os.path.basename(tb.tb_next.tb_frame.f_code.co_filename) in (
            'cx_watcher.py','course_cards.py','chapter_ui.py','quiz_ui.py'):
        tb = tb.tb_next
    return f'{kind}（{tb.tb_frame.f_code.co_name} 第 {tb.tb_lineno} 行）' if tb else kind


def check_node_results(results):
    attempts = sum(row.get('node_attempts', 0) for row in results)
    failures = sum(row.get('node_failures', 0) for row in results)
    if attempts and failures == attempts:
        raise RuntimeError(f'本班 {attempts} 次章节处理全部失败，详见分阶段日志和状态快照')
    if failures:
        print(f'::warning::本班章节处理异常 {failures}/{attempts} 次，详见日志与看板', flush=True)


def run_course(page: Page, session: requests.Session, c: dict, deadline_ts: float,
               cursor: str = '', seen=None, slice_end=None, refresh=None, deferred=None) -> dict:
    """按节点轮转，单个长任务允许用完本节点的实际时长。每个节点只尝试一次。"""
    stat = {'course': c['name'], 'videos': 0, 'audios': 0, 'quizzes': 0,
            'materials': 0, 'left': None, 'done_pt': None, 'total_pt': None,
            'err': '', 'issues': Counter(), 'cursor': cursor, 'more': False,
            'node_attempts': 0, 'node_failures': 0}
    if seen is None:
        seen = set()
    if deferred is None:
        deferred = {}
    last_kid = None
    checked_pages = False
    try:
        while time.time() < deadline_ts:
            for attempt in range(2):
                try:
                    page.goto(course_stu_url(session, c), wait_until='domcontentloaded', timeout=45000)
                    tree = goto_chapter_tree(page)
                    if tree or empty_catalog(page):
                        break
                except Exception:
                    if attempt:
                        raise
                page.wait_for_timeout(2000)
            if tree is None:
                if empty_catalog(page):
                    stat['left'] = 0
                    log(f"[{c['name']}] 平台明确显示暂无章节内容")
                else:
                    stat['err'] = '未加载章节目录'
                return stat
            progress = parse_progress(tree)
            if progress:
                stat['done_pt'], stat['total_pt'] = progress
                log(f"[{c['name']}] 任务点进度 {progress[0]}/{progress[1]}")
            pending = unfinished_nodes(tree)
            stat['left'] = len(pending)
            if last_kid and checked_pages:
                if any(n['kid'] == last_kid for n in pending):
                    log('  已访问章节分页，目录尚未显示完成，本班不重复打开')
                elif tree.locator(f'#cur{last_kid} .icon_yiwanc').count():
                    log('  目录复核：本章节已显示完成标记')
                else:
                    log('  目录未找到原章节，不计作已完成')
            checked_pages = False
            if last_kid and last_kid not in deferred and any(n['kid'] == last_kid for n in pending):
                stat['issues']['复查仍有待办的章节'] += 1
            waiting = deferred_nodes(pending, deferred, time.time())
            for kid in waiting - seen:
                stat['issues']['待教师发布，稍后复查'] += 1
            seen.update(waiting)
            nodes = rotate_nodes(pending, stat['cursor'], seen)
            if not nodes:
                return stat
            if last_kid and ((refresh and refresh()) or (slice_end and time.time() >= slice_end)):
                stat['more'] = True
                return stat
            node = nodes[0]
            last_kid = stat['cursor'] = node['kid']
            seen.add(last_kid)
            log(f"→ 节点 {node['title'][:30]}，本班候选 {len(nodes)} 个")
            stat['node_attempts'] += 1
            stage = '点击章节'
            try:
                if not open_node(page, tree, last_kid):
                    stat['issues']['章节入口不可点击'] += 1
                    stat['node_failures'] += 1
                    continue
                stage = '等待章节导航'
                if not wait_for_chapter(page, last_kid, deadline_ts):
                    stat['issues']['章节卡片加载超时'] += 1
                    stat['node_failures'] += 1
                    log('  等待目标章节超时，本轮跳过')
                    continue
                stage = '初始化任务卡'
                # 等卡片容器装载完毕。含视频或文档时给播放器保留初始化时间。
                page.wait_for_timeout(1600)
                if not only_teacher_blocked(page):
                    page.wait_for_timeout(4900)
                stage = '处理章节分页'
                outcome = process_node(page, stat, deadline_ts)
                checked_pages = outcome is not None and time.time() < deadline_ts
                if outcome is True and not node.get('visit_only'):
                    deferred[last_kid] = time.time() + 24*3600
                    log('  仅有教师未发布任务，保留待办，24 小时内不再进入')
            except Exception as exc:
                stat['node_failures'] += 1
                stat['issues']['章节页面异常'] += 1
                log(f'  {stage}失败：{safe_error(exc)}，继续其他章节')
    except Exception as exc:
        stat['err'] = '课程访问失败 ' + type(exc).__name__
        log(f"[{c['name']}] {stat['err']}")
    return stat


def deferred_nodes(pending, deferred, now):
    """只有老师明确未发布的节点可延后。目录零任务无完成勾的页面仍需自然访问。"""
    present = {n['kid'] for n in pending if not n.get('visit_only')}
    for kid in list(deferred):
        if kid not in present or deferred[kid] <= now:
            del deferred[kid]
    return set(deferred)


def rotate_nodes(pending, cursor, seen):
    offset = next((i+1 for i,n in enumerate(pending) if n['kid'] == cursor), 0)
    return [n for n in pending[offset:] + pending[:offset] if n['kid'] not in seen]


def enqueue_new(courses, latest, queue, ledger, only=''):
    known = {(c['cid'], c['clazz']) for c in courses}
    added = []
    for c in latest:
        pair = c['cid'], c['clazz']
        if pair not in known:
            added.append(c)
            known.add(pair)
    if not added:
        return False
    courses.extend(added)
    ensure_priority_file(added)
    candidates = pick_courses(ledger, added, datetime.now(CST), load_priority())
    fresh = [c for c in candidates if not only or only in c['name']]
    queue.extendleft(reversed(fresh))
    log(f'发现新班级 {len(added)} 个，优先加入 {len(fresh)} 个')
    return bool(fresh)


def main() -> None:
    # 班次入口：门禁/轮转/班内硬停的调度决策全在 scheduler.py，
    # 本函数只负责执行（选课 → 刷课 → 记账）
    now = datetime.now(CST)
    rt = load_ledger()
    # 跨班恢复个人端点的每日配额
    AI_PERSONAL_USAGE.update(rt.get("nim_usage") or {})
    # 缓存只在本次运行内保留。
    iso = now.isoformat(timespec="seconds")
    force = force_enabled()
    discover = discovery_only()
    reason = admission(now, rt)
    if reason:
        # 被门拒绝的班次不写账本：last_tick 恒指最近一次「真跑」的班。
        # 否则排队醒来的秒退班会刷新时钟，连锁吞掉后续正常班
        # （08:47 备路班排队 5.5h 醒来秒退 → 14:37 主路午班被 345 分钟门误拦）
        log(reason)
        return
    if force:
        log("force=true，跳过间隔检查，本班强制开刷")
    if not discover and on_actions():
        rt["last_tick"] = iso
    user = os.environ.get("CX_PHONE", "")
    pwd = os.environ.get("CX_PASSWORD", "")
    only = os.environ.get("CX_COURSE", "")  # 指定课程名（试水用）
    if not (user and pwd):
        print("缺少 CX_PHONE / CX_PASSWORD", file=sys.stderr)
        sys.exit(1)
    global SHIFT_END
    cutoff = execution_cutoff(now)
    # 预留浏览器关闭和快照写入时间，硬停不受网络等待或页面脚本影响。
    deadline = SHIFT_END = cutoff - 60
    if time.time() >= deadline:
        log('距截止时间不足一分钟，跳过本次运行')
        return
    session = build_session(user, pwd)
    courses = list_courses(session)
    if not courses:
        raise RuntimeError("未能加载课程清单，保留已有快照")
    if discover and not any(is_new(c, rt) for c in courses):
        log('未发现新班级，不改账本或看板')
        return
    ensure_priority_file(courses)
    priority = load_priority()
    silent = bool(priority)
    todo = pick_courses(rt, courses, now, priority=priority or None)
    if discover:
        todo = [c for c in todo if is_new(c, rt)]
        if not todo:
            return
    if silent:
        log(f"优先级模式生效（{len(priority)} 门已定序）——本轮飞书通知静音")
    if only:
        todo = [c for c in todo if only in c["name"]]
    if not todo or time.time() >= deadline - 20:
        return
    if os.getenv('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf8') as out:
            print('started=true', file=out)
    log(f"到期课程 {len(todo)}/{len(courses)} 门："
        + "、".join(c["name"][:10] for c in todo[:8]))
    log("AI 已装配模型：" + "、".join(label(e) for e in ai_endpoints()))
    results_by_key = {}
    seen = defaultdict(set)
    queue = deque(todo)
    original = rt['progress'].copy()
    next_check = time.time() + 300

    def refresh():
        nonlocal next_check
        if time.time() < next_check or time.time() >= deadline - 25:
            return False
        next_check = time.time() + 300
        try:
            return enqueue_new(courses, list_courses(session), queue, rt, only)
        except Exception as exc:
            log(f'刷新清单失败 {type(exc).__name__}，保留原队列')
            return False
    with sync_playwright() as p:
        b = p.chromium.launch(
            headless=True,
            args=["--mute-audio", "--no-sandbox",
                  "--autoplay-policy=no-user-gesture-required"])
        ctx = b.new_context(user_agent=UA, viewport={"width": 1440, "height": 900})
        ctx.add_cookies(cookies_for_browser(session))
        page = ctx.new_page()
        while time.time() < deadline - 20:
            refresh()
            if not queue:
                break
            c = queue.popleft()
            if time.time() >= deadline - 20:
                break
            k = c["cid"] + c["clazz"]
            rt["last_try"][k] = datetime.now(CST).isoformat(timespec="seconds")
            # 刷前快照（账本旧值）：用于「新增完成」判定——只有从未完成
            # 跨越到完成的课才推，历史已完成的课不推
            prev = original.get(k) or {}
            prev_done = prev.get("done")
            prev_left = prev.get("left")
            stat = run_course(page, session, c, deadline, rt.setdefault('cursor', {}).get(k,''),
                              seen[k], time.time()+15*60, refresh,
                              rt.setdefault('teacher_retry', {}).setdefault(k, {}))
            rt['cursor'][k] = stat.pop('cursor')
            if stat.pop('more'):
                queue.append(c)
            stat['key'] = k
            old = results_by_key.get(k)
            if old:
                for field in ('audios','videos','materials','quizzes','issues','node_attempts','node_failures'):
                    stat[field] += old[field]
            if stat['err'] and stat['total_pt'] is None:
                last = rt['progress'].get(k, {})
                stat.update(done_pt=last.get('done'), total_pt=last.get('total'), left=last.get('left'))
            results_by_key[k] = stat
            log(f"  本班已覆盖 {len(results_by_key)}/{len(courses)} 个班级，待轮转 {len(queue)}")
            if stat["err"]:
                rt["errors"][k] = stat["err"]
            else:
                rt["last_ok"][k] = iso
                rt["errors"].pop(k, None)
            rt["progress"][k] = {"name": c["name"], "left": stat["left"],
                                 "materials": stat["materials"],
                                 "done": stat["done_pt"], "total": stat["total_pt"]}
            # 新增完成判定：本次刷到 done==total（非 0）且从未推送过。
            # 首见即完成（账本无历史）须有本班刷动量——空跑发现历史完成
            # 的课不算新增；跨班补发：上次已知 done < 本次 done 且已到
            # total（上一班刷完但预算耗尽未通知的场景）
            newly = False
            if (stat["left"] == 0 and stat["total_pt"]
                    and stat["done_pt"] == stat["total_pt"]
                    and k not in rt["pushed"]):
                if prev_done is None:
                    newly = (stat["videos"] > 0 or stat["quizzes"] > 0
                             or stat["materials"] > 0 or stat["audios"] > 0)
                else:
                    newly = prev_done < stat["done_pt"] or (prev_left or 0) > 0
            if newly:
                stat["newly_finished"] = True
            rt['nim_usage'] = dict(AI_PERSONAL_USAGE)
            rt.pop('ans_cache', None)
            save_ledger(rt)
        b.close()
    # 看板快照（全量：本轮结果 + 账本 progress 合并；未到期的课按账本显示）
    results = list(results_by_key.values())
    snap_courses = []
    for c in courses:
        k = c["cid"] + c["clazz"]
        if k in results_by_key:
            snap_courses.append(results_by_key[k])
        else:
            prog = rt["progress"].get(k) or {}
            snap_courses.append({"course": c["name"], "videos": 0, "quizzes": 0,
                                 "materials": 0,
                                 "left": prog.get("left"),
                                 "done_pt": prog.get("done"),
                                 "total_pt": prog.get("total"),
                                 "err": "" if prog else "本轮预算未及"})
    snap = {
        "updated_at": datetime.now(CST).strftime("%Y-%m-%d %H:%M"),
        "audios": sum(r["audios"] for r in results),
        "videos": sum(r["videos"] for r in results),
        "quizzes": sum(r["quizzes"] for r in results),
        "materials": sum(r["materials"] for r in results),
        # finished 字段被 update_readme.py 渲染依赖，改快照结构须同步检查
        "finished": sum(1 for r in results
                        if r.get('newly_finished')),
        "courses": snap_courses,
    }
    os.makedirs("data", exist_ok=True)
    with open("data/status.json.tmp", "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=1)
    os.replace("data/status.json.tmp", "data/status.json")
    # 通知：推「新增完成」的课——本班刷完的，或跨班刷完但未通知过的；
    # 记账后永不重复
    today = now.date().isoformat()
    msgs: list[str] = []
    for r in snap_courses:
        if not r.get("newly_finished") or r.get("key", "") in rt["pushed"]:
            continue
        k = r["key"]
        prog = (f"，总进度 {r['done_pt']}/{r['total_pt']}"
                if r.get("total_pt") is not None else "")
        inc = []
        if r.get("audios"):
            inc.append(f"音频 {r['audios']} 个")
        if r["videos"]:
            inc.append(f"本轮视频 {r['videos']} 个")
        if r["quizzes"]:
            inc.append(f"测验 {r['quizzes']} 个")
        if r.get("materials"):
            inc.append(f"课件 {r['materials']} 份")
        detail = "、".join(inc)
        msgs.append(f"🎉《{r['course']}》全部任务点已刷完"
                    + (f"（{detail}{prog}）" if detail else f"（{prog}）"))
        rt["pushed"][k] = today
    # 异常通知按日去重（审计问题 3）：同一持续性错误同一日只推一条，
    # err_pushed 记账；错误清零（成功）后再次失败会重新推
    err_items = []
    for k, v in rt["errors"].items():
        if rt.setdefault("err_pushed", {}).get(k) != today:
            err_items.append(f"{rt['progress'].get(k, {}).get('name', k)}: {v}")
            rt["err_pushed"][k] = today
    if err_items:
        msgs.append("⚠️ 刷课异常: " + "; ".join(err_items)[:400])
    if silent:
        # 优先级模式：只刷不报（用户 2026-12-13 要求，删空 priority 文件即恢复通知）
        open(PUSH_FILE, "w").close()
        log("优先级模式：本轮飞书通知静音")
    elif msgs:
        with open(PUSH_FILE, "w", encoding="utf-8") as f:
            f.write("\n".join(msgs))
        log(f"待推内容 {len(msgs)} 条 → {PUSH_FILE}")
    else:
        log("常规成功静默轮，无待推内容")
    log(f"本轮: 音频 {snap['audios']} 视频 {snap['videos']} 测验 {snap['quizzes']} 课件 {snap['materials']}，"
        f"处理 {len(results)}/{len(courses)} 门")
    MODELS.summary()
    # AI 调用控制状态落账：日配额计数 + 临时缓存不落盘
    rt["nim_usage"] = dict(AI_PERSONAL_USAGE)
    rt.pop("ans_cache", None)  # 不把答案写入公开仓库
    save_ledger(rt)
    check_node_results(results)


if __name__ == "__main__":
    from run_shift import supervise
    sys.exit(supervise())
