# -*- coding: utf-8 -*-
"""cx_watcher.py — 超星学习通挂机刷课引擎（协议实现）。

机制：心跳由超星页面自身前端 JS 上报，本模块只负责打开章节学习页、
让 <video> 保持 playing（play + muted + 防暂停 + 1x 倍速），时长自然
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
- 题型映射：0=单选 1=多选 3=判断，[2,4..10]=填空
- 弹题 .ans-videoquiz-opt label
"""
from __future__ import annotations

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

from scheduler import (CST, ensure_priority_file, force_enabled, gate,
                       load_ledger, load_priority, pick_courses,
                       save_ledger, shift_deadline)

AES_KEY = b"u2oh6Vu^HWe4_AES"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36")

PUSH_FILE = "/tmp/push-message.txt"
VIDEO_MAX_SEC = int(os.environ.get("VIDEO_MAX_SEC", "7200"))
WATCH_INTERVAL = 30
PER_VIDEO_POLL = 15

_type_map = {0: "single", 1: "multiple", 3: "judgement"}


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# 登录
# ---------------------------------------------------------------------------
def aes_encrypt(plain: str) -> str:
    from Crypto.Cipher import AES
    from Crypto.Util.Padding import pad
    cipher = AES.new(AES_KEY, AES.MODE_CBC, AES_KEY)
    return base64.b64encode(cipher.encrypt(pad(plain.encode("utf-8"), 16))).decode()


def build_session(username: str, password: str) -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
    s.get("https://passport2.huuc.edu.cn/login", params={"fid": "12"}, timeout=30)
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
    html = session.get(
        "https://mooc2-ans.huuc.edu.cn/visit/courses/list",
        params={"v": "1", "rss": "1", "start": "0", "size": "100"},
        timeout=40).text
    out, seen = [], set()
    for m in re.finditer(r"stucoursemiddle\?([^\"'\s>]+)", html):
        q = {k: v[0] for k, v in parse_qs(m.group(1)).items()}
        cid, clazz, cpi = q.get("courseid"), q.get("clazzid"), q.get("cpi")
        if not (cid and clazz and cpi) or (cid, clazz) in seen:
            continue
        seen.add((cid, clazz))
        nm = re.search(r'class="course-name[^"]*"[^>]*title="([^"]*)"',
                       html[m.end():m.end() + 2500])
        out.append({"cid": cid, "clazz": clazz, "cpi": cpi,
                    "name": nm.group(1) if nm else "?"})
    return out


def course_stu_url(session: requests.Session, c: dict) -> str:
    """stucoursemiddle 302 落地 URL（enc 现铸，每次现取）。偶发限流重试。"""
    last = None
    for i in range(3):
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
    page.wait_for_timeout(5000)
    tree = None
    for f in page.frames:
        try:
            if f.locator(".chapter_item").count():
                tree = f
                break
        except Exception:
            continue
    if tree is None:
        return None  # 无章节内容的课，正常路径不计 err
    page.wait_for_timeout(2000)
    return tree


def parse_progress(tree: Frame) -> tuple[int, int] | None:
    """章节树头部「已完成任务点: x/y」；数字被 <span> 隔开，先剥标签再匹配。"""
    text = re.sub(r"<[^>]+>", "", tree.content())
    m = re.search(r"已完成任务点[:：]?\s*(\d+)\s*/\s*(\d+)", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def unfinished_nodes(tree: Frame) -> list[dict]:
    """章节树里未完成节点（同块内无 icon_yiwanc）。"""
    html = tree.content()
    ms = list(re.finditer(
        r'<div class="chapter_item"[^>]*id="cur(\d+)"[^>]*title="([^"]*)"', html))
    out = []
    for i, m in enumerate(ms):
        end = ms[i + 1].start() if i + 1 < len(ms) else len(html)
        if "icon_yiwanc" not in html[m.start():end]:
            out.append({"kid": m.group(1), "title": m.group(2)})
    return out


# ---------------------------------------------------------------------------
# 视频挂机
# ---------------------------------------------------------------------------
def watch_video(page: Page, deadline_ts: float,
                target_frame: Frame | None = None) -> bool | str:
    """videojs API 触发播放（裸 video.play() 在 preload=none 时会被吞），
    挂机到 ended。
    target_frame 由 scan_task_frames 指定（一个节点多个视频任务点时逐个刷）；
    未指定时自动搜索。返回 True=刷完 / False=真失败 / "budget"=预算将尽。"""
    video_frame = target_frame
    if video_frame is None:
        for f in page.frames:
            try:
                if "video" in f.url and f.locator("video").count():
                    video_frame = f
                    break
            except Exception:
                continue
    if video_frame is None:  # 兜底：任意含 video 的 frame
        for f in page.frames:
            try:
                if f.locator("video").count():
                    video_frame = f
                    break
            except Exception:
                continue
    if video_frame is None:
        log("  无 video 元素")
        return False

    # videojs 播放器 API：muted + play + 防暂停 + ready 重试
    started = video_frame.evaluate("""() => {
        try {
            let pl = null;
            if (window.videojs && typeof videojs.getPlayers === 'function') {
                const ps = videojs.getPlayers();
                pl = ps[Object.keys(ps)[0]];
            }
            if (!pl && window.player && window.player.play) pl = window.player;
            const v = document.querySelector('video');
            if (!pl && !v) return 'no-player';
            const kick = () => {
                if (pl) { pl.muted(true); pl.play().catch(() => {}); }
                else { v.muted = true; v.play().catch(() => {}); }
            };
            if (pl) {
                pl.muted(true);
                if (!pl._cxKeepAlive) {
                    pl._cxKeepAlive = true;
                    pl.on('pause', () => { if (!pl.ended()) kick(); });
                }
                pl.ready(kick);
            }
            kick();
            if (v && !v._cxKeepAlive) {
                v._cxKeepAlive = true;
                v.addEventListener('pause', () => { if (!v.ended) {
                    if (window.videojs) { const ps = videojs.getPlayers();
                        const p2 = ps[Object.keys(ps)[0]]; if (p2) p2.play().catch(() => {}); }
                    else v.play().catch(() => {}); } });
            }
            if (pl && pl.load) try { pl.load(); } catch (e) {}
            return 'kicked';
        } catch (e) { return 'ERR ' + e.message; }
    }""")
    log(f"  启动播放: {started}")

    # 等元数据（MSE/延迟加载：play 后 duration 才从 NaN 变有效值）
    duration = 0.0
    for _ in range(36):
        try:
            duration = video_frame.locator("video").first.evaluate(
                "el => el.duration") or 0
            if duration == duration and duration > 0:  # 非 NaN
                break
        except Exception:
            pass
        page.wait_for_timeout(5000)
    if not (duration == duration and duration > 0):
        log("  video duration 拿不到，跳过")
        return False
    if time.time() + duration > deadline_ts:
        log(f"  时长 {duration:.0f}s 超出本轮预算，留下一轮")
        return "budget"

    log(f"  挂机开始 dur={duration:.0f}s")
    vloc = video_frame.locator("video").first
    start = time.time()
    while time.time() - start < VIDEO_MAX_SEC:
        page.wait_for_timeout(PER_VIDEO_POLL * 1000)
        try:
            st = vloc.evaluate(
                "el => ({t: el.currentTime, e: el.ended, p: el.paused})")
        except Exception:
            return False  # frame detached（可能已完成切换）
        remain = duration - st["t"]
        log(f"  进度 {st['t']:.0f}/{duration:.0f}s paused={st['p']} ended={st['e']}")
        if st["e"] or remain <= 2:
            log("  视频完成")
            return True
        if time.time() + remain + 60 > deadline_ts:
            log("  预算将尽，退出本轮（下轮续刷）")
            return "budget"
        if st["p"]:
            try:
                video_frame.evaluate("""() => {
                    try {
                        const ps = videojs.getPlayers();
                        const pl = ps[Object.keys(ps)[0]];
                        if (pl) { pl.muted(true); pl.play().catch(() => {}); return; }
                    } catch (e) {}
                    const v = document.querySelector('video');
                    if (v) v.play().catch(() => {});
                }""")
            except Exception:
                return False
    return False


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
# 熔断：同一端点连续失败 3 次冷冻 10 分钟（429/超时型失败快速止损，
# 后续题目不再逐条撞死车道，failover 直达活端点）
AI_FAIL_BREAKS: dict[str, list] = {}      # "base|model" → [连续失败数, 冷冻截止ts]
AI_BREAK_N = 3
AI_BREAK_SECS = 600

# 个人 key 端点日配额（保底额度防失控保险丝）：跨班经账本 nim_usage 持久化
AI_PERSONAL_QUOTA = {
    "integrate.api.nvidia.com": int(os.environ.get("NIM_DAILY_LIMIT", "200")),
}
AI_PERSONAL_USAGE = {"date": "", "count": 0}

# 答案缓存：同题（跨班重复出现的测验题）零消耗；经账本 ans_cache 持久化
AI_ANS_CACHE: dict[str, str] = {}
AI_CACHE_MAX = 800


# 熔断：死车道快速止损，后续题目直达活端点。
# 失败分级：timeout 型（60s 读超时，上游挂起）1 次即熔断 20 分钟；
# quota 型（429 共享额度耗尽）连续 3 次熔断 10 分钟（额度恢复窗口短）；
# 其他型按 quota 同款。无分级时链尾保底（NIM）会被 28 条慢失败车道
# 永远挡住（每条 60s 超时 = 单题烧 28 分钟才轮到保底）——分级熔断让
# 第 1 题烧完即熔断、后续题目直达活端点
AI_FAIL_BREAKS: dict[str, list] = {}      # "base|model" → [连续失败数, 冷冻截止ts]
AI_BREAK_N = 3
AI_BREAK_QUOTA_SECS = 600                 # 429 型：3 连败熔断 10 分钟
AI_BREAK_TIMEOUT_SECS = 1200              # timeout 型：1 次熔断 20 分钟


def _ep_id(base: str, model: str) -> str:
    return f"{base}|{model}"


def _ep_frozen(ep: str) -> bool:
    st = AI_FAIL_BREAKS.get(ep)
    return bool(st and len(st) == 2 and st[1] > time.time())


def _ep_fail(ep: str, kind: str = "other") -> None:
    st = AI_FAIL_BREAKS.get(ep) or [0, 0.0]
    st[0] = int(st[0]) + 1
    if kind == "timeout":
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
    raw = question + "|" + "|".join(options) + "|" + kind
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def ai_answer(question: str, options: list[str], kind: str = "choice") -> str | None:
    """返回答案文本；多端点按序 failover，全部失败返回 None。
    kind：choice=选择/判断（带选项）；blank=填空（答案精确、多空用 | 分隔）；
    short=简答（2-3 句）。缓存命中直接返回（同题零消耗）；连续失败端点
    熔断跳过；NIM 个人 key 端点受日配额保险丝保护。"""
    ck = _cache_key(question, options, kind)
    hit = AI_ANS_CACHE.get(ck)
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
    # 活端点优先：熔断冷冻中的端点排到末尾再试（每 20 分钟解冻重探一次）
    # ——白天公共池全挂时，首题熔断完毕，后续题目直达 NIM 保底
    eps = ai_endpoints()
    live = [e for e in eps if not _ep_frozen(_ep_id(e[0], e[2]))]
    frozen = [e for e in eps if _ep_frozen(_ep_id(e[0], e[2]))]
    ordered_eps = live + frozen
    for idx, (base, key, model) in enumerate(ordered_eps, 1):
        ep = _ep_id(base, model)
        if _ep_frozen(ep):
            continue
        if not _personal_allow(base, now):
            log(f"  AI 端点{idx} 日配额已满（{base.split('//')[-1]}），跳过")
            continue
        r = None
        try:
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            r = requests.post(f"{base}/chat/completions", timeout=25, json={
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
                # reasoning 型模型（Qwen3.6/gpt-oss 等）先思考后输出：不传
                # max_tokens 时部分网关默认上限过小，思考未完即截断、
                # content 为空；500 覆盖思考+短答案
                "max_tokens": 500,
            }, headers=headers)
            data = r.json()
            msg = data["choices"][0]["message"]
            text = (msg.get("content") or "").strip()
            if not text:
                # content 未轮到/为空而思考字段有内容：取思考尾部兜底。
                # 兼容两种字段名：reasoning（dsh/OVH Qwen3.6 系）与
                # reasoning_content（NIM/DeepSeek 系）
                think = (msg.get("reasoning") or msg.get("reasoning_content")
                         or "").strip()
                if think:
                    tail = think.splitlines()[-1].strip()
                    if tail:
                        text = tail
            if text:
                _ep_ok(ep)
                _personal_charge(base, now)
                host = base.split("//")[-1].split("/")[0]
                log(f"  AI 端点{idx} 成功（{host}×{model}）：{text[:24]}")
                AI_ANS_CACHE[ck] = text
                while len(AI_ANS_CACHE) > AI_CACHE_MAX:
                    AI_ANS_CACHE.pop(next(iter(AI_ANS_CACHE)))
                return text
            _ep_fail(ep, _classify_fail(r, Exception("")))
            log(f"  AI 端点{idx} 空响应")
        except Exception as e:
            _ep_fail(ep, _classify_fail(r, e))
            resp = ""
            try:
                resp = (r.text or "").replace("\n", " ")[:120]
            except Exception:
                pass
            log(f"  AI 端点{idx} 失败: {str(e)[:70]} | "
                f"HTTP{getattr(r, 'status_code', '?')} 响应: {resp}")
    return None


def match_options(answer: str, options: list[str]) -> list[int]:
    """AI 答案 → 选项下标（字母/文本模糊匹配）。"""
    ans = answer.strip()
    picks: list[int] = []
    if re.fullmatch(r"[A-Za-z](\s*,\s*[A-Za-z])*", ans):
        for ch in re.findall(r"[A-Za-z]", ans):
            idx = ord(ch.upper()) - 65
            if 0 <= idx < len(options):
                picks.append(idx)
        if picks:
            return picks
    for i, o in enumerate(options):
        if o and (o in ans or ans in o):
            picks.append(i)
    if not picks:  # 判断题兜底：对/错关键词
        pos = any(k in ans for k in ("对", "正确", "√", "是"))
        neg = any(k in ans for k in ("错", "错误", "×", "否"))
        if pos and not neg and len(options) >= 2:
            picks = [0] if any(k in options[0] for k in ("对", "正确", "√")) else [1]
        elif neg and not pos and len(options) >= 2:
            picks = [1] if any(k in options[0] for k in ("对", "正确", "√")) else [0]
    return picks


# ---------------------------------------------------------------------------
# 章节测验答题（选择器依据 ocs.user.js:19468-19544）
# ---------------------------------------------------------------------------
def solve_quiz(page: Page, frame: Frame) -> str:
    """对含 .TiMu 的 work frame 答题。返回结果摘要。"""
    timu = frame.locator(".TiMu")
    n = timu.count()
    if not n:
        return "无题目"
    log(f"  章节测验：{n} 题")
    filled = skipped = 0
    for i in range(n):
        q = timu.nth(i)
        try:
            title = (q.locator(".Zy_TItle .clearfix").first
                     .inner_text(timeout=4000).strip())
        except Exception:
            try:
                title = q.locator(".firstUlList").first.inner_text(timeout=3000).strip()
            except Exception:
                skipped += 1
                continue
        title = re.sub(r"^\d+[。、.]\s*", "", title)
        title = re.sub(r"（\d+\.\d+分?）?", "", title).strip()
        try:
            ttype = int(q.locator('input[id^="answertype"]').first
                        .evaluate("el => el.value"))
        except Exception:
            ttype = -1
        # 选项文本
        opts: list[str] = []
        opt_loc = q.locator("ul li .after, ul li label:not(.before)")
        for j in range(opt_loc.count()):
            t = opt_loc.nth(j).inner_text().strip()
            t = re.sub(r"^[A-Za-z][.、．]\s*", "", t)
            if t:
                opts.append(t)
        kind = _type_map.get(ttype, "completion" if ttype in (2, 4, 5, 6, 7, 8, 9, 10) else "?")
        log(f"  Q{i + 1}[{kind}] {title[:40]}")
        ans = ai_answer(title, opts if kind != "completion" else [],
                        kind="blank" if kind == "completion" else "short")
        if not ans:
            skipped += 1
            continue
        try:
            if kind in ("single", "multiple", "judgement"):
                picks = match_options(ans, opts)
                if not picks:
                    skipped += 1
                    continue
                lis = q.locator("ul li")
                for p in picks:
                    if p < lis.count():
                        # 本地实证 2026-12-07：点击 li 本身可选中（li 内
                        # label 有 before 修饰层，直接点 label 超时）
                        li = lis.nth(p)
                        li.click(timeout=4000)
                        page.wait_for_timeout(300)
                filled += 1
            elif kind == "completion":
                # 2026-12-14 修复（Run#128 诊断）：隐藏 textarea 的 fill 会
                # 30 秒超时并中断整题处理，把真正的 UEditor 通道堵死——
                # 现按可见性选通道、短超时、每通道独立容错
                filled_now = False
                tas = q.locator("textarea")
                n_ta = tas.count()
                parts = ([p.strip() for p in ans.split("|") if p.strip()]
                         or [ans])
                # 通道1：可见 textarea（不可见的 UEditor 数据层直接跳过）
                for t in range(n_ta):
                    try:
                        ta = tas.nth(t)
                        if not ta.is_visible():
                            continue
                        val = parts[t] if t < len(parts) else parts[-1]
                        ta.fill(val[:800], timeout=2500)
                        filled_now = True
                    except Exception:
                        continue
                # 通道2：UEditor 富文本 iframe（doHomeWorkNew 简答题主通道，
                # OCS 19539-19541 同款 contentDocument.body.innerHTML；置入后
                # 触发 input/change 事件，保存时才能读到内容）
                ifrs = q.locator("iframe")
                for k in range(ifrs.count()):
                    try:
                        cf = ifrs.nth(k).element_handle().content_frame()
                        if cf is None:
                            continue
                        cf.evaluate(
                            "a => { if (!document.body) return;"
                            " document.body.innerHTML = a;"
                            " document.body.dispatchEvent(new Event('input', {bubbles: true}));"
                            " document.body.dispatchEvent(new Event('change', {bubbles: true}));"
                            " }", ans[:800])
                        filled_now = True
                    except Exception:
                        continue
                if filled_now:
                    try:
                        q.locator("[onclick*=saveQuestion]").first.click(timeout=3000)
                    except Exception:
                        pass
                    filled += 1
                else:
                    skipped += 1
            else:
                skipped += 1
        except Exception as e:
            log(f"  填写失败: {str(e)[:60]}")
            skipped += 1
    # 提交（本地实证 2026-12-07：提交按钮 = work/doHomeWorkNew frame 的
    # a.btnSubmit（onclick=btnBlueSubmit）；点击后弹「提示」对话框
    # （.popDiv .popBottom），按钮为「提交」（蓝色 btnBlue）与「取消」
    # ——没有「确定」按钮，旧 text=/^提交|确定/ 两段式找不到弹窗按钮）
    submitted = False
    for f in page.frames:
        try:
            btn = f.locator("a.btnSubmit:visible").first
            if btn.count():
                btn.click(timeout=4000)
                page.wait_for_timeout(2500)
                # 弹窗确认：popBottom 里的「提交」（避开 work frame 同文本
                # 的提交按钮，用可见+短文本过滤）
                for f2 in page.frames:
                    try:
                        ok = f2.locator(
                            ".popBottom a:visible, .popDiv a.btnBlue:visible"
                        ).first
                        if ok.count() and ok.is_visible():
                            txt = ok.inner_text().strip()
                            if txt == "提交":
                                ok.click(timeout=3000)
                                submitted = True
                                print(f"  弹窗确认已点（{txt}）")
                                break
                    except Exception:
                        continue
                # 兜底：可见短文本「提交」（弹窗容器内优先）
                if not submitted:
                    for f2 in page.frames:
                        try:
                            cand = f2.locator("a:visible").filter(
                                has_text=re.compile(r"^提交$")).first
                            if cand.count() and cand.is_visible():
                                cand.click(timeout=3000)
                                submitted = True
                                print(f"  弹窗提交兜底已点 frame")
                                break
                        except Exception:
                            continue
                break
        except Exception:
            continue
    state = "已提交" if submitted else "已填写未提交（未找到可点的提交按钮）"
    log(f"  测验完成: 填 {filled} 跳 {skipped}，{state}")
    return f"填{filled}/跳{skipped}/{state}"


def handle_pop_quiz(page: Page) -> None:
    """视频弹题（.ans-videoquiz-opt）：AI 一次，失败点第一个。"""
    for f in page.frames:
        try:
            quiz = f.locator(".ans-videoquiz-opt")
            if not quiz.count():
                continue
            opts = [quiz.nth(i).inner_text().strip() for i in range(quiz.count())]
            ans = ai_answer("视频弹出题目（题干未知，凭选项常识选）", opts)
            idx = match_options(ans, opts) if ans else []
            target = quiz.nth(idx[0] if idx else 0)
            try:
                target.locator("xpath=..").locator("label input").first.click(timeout=2000)
            except Exception:
                target.click(timeout=3000)
            try:
                f.locator(".ans-videoquiz-submit, [class*=videoquiz] button").first.click(timeout=2000)
            except Exception:
                pass
            log("  视频弹题已处理")
        except Exception:
            continue


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def scan_task_frames(page: Page) -> tuple[list[Frame], Frame | None, list[Frame]]:
    """枚举卡片页 iframe：全部 video / 测验 / PDF-PPT 课件 frame。

    一个节点可含多个视频任务点——只刷第一个会让节点永不点亮、
    反复重刷同一视频。PDF/PPT 在线课件实测使用 /ananas/modules/pdf/；
    work frame 已提交时无 .TiMu，URL 特征放宽，由调用方二次区分。"""
    video_frames: list[Frame] = []
    quiz_frame = None
    material_frames: list[Frame] = []
    for f in page.frames:
        try:
            u = f.url
            if re.search(r"/ananas/modules/pdf/", u, re.I):
                material_frames.append(f)
            elif "video" in u and f.locator("video").count():
                video_frames.append(f)
            elif re.search(r"/work/|/exam-ans/|doHomeWorkNew|work/view", u):
                quiz_frame = f
        except Exception:
            continue
    return video_frames, quiz_frame, material_frames


def read_courseware(page: Page, frame: Frame, deadline_ts: float) -> bool | str:
    """等待一个超星 PDF/PPT 在线课件加载，并滚动浏览可见页面。

    课程平台实测 PDF 与 PPT 均嵌在 /ananas/modules/pdf/index.html，
    viewer 以图片/文本呈现；这里只读加载内容，不播放视频或触碰测验。"""
    if time.time() >= deadline_ts:
        return "budget"
    try:
        frame.wait_for_load_state("load", timeout=8000)
    except Exception:
        pass
    try:
        frame.wait_for_function(
            "() => document.readyState === 'complete' && "
            "(document.images.length === 0 || "
            "Array.from(document.images).some(i => i.complete && i.naturalWidth > 0))",
            timeout=8000)
    except Exception:
        pass
    try:
        info = frame.evaluate("""() => ({
            text: (document.body?.innerText || '').trim(),
            images: document.images.length,
            loadedImages: Array.from(document.images).filter(i => i.complete && i.naturalWidth > 0).length,
            height: Math.max(document.documentElement?.scrollHeight || 0, document.body?.scrollHeight || 0),
            viewport: window.innerHeight || 1
        })""")
        if not info["text"] and not info["loadedImages"]:
            log("  课件 viewer 未呈现可读内容")
            return False
        height = max(1, int(info["height"]))
        viewport = max(1, int(info["viewport"]))
        steps = min(20, max(1, (height + viewport - 1) // viewport))
        for i in range(steps):
            if time.time() >= deadline_ts:
                return "budget"
            y = min(i * viewport, max(0, height - viewport))
            frame.evaluate("y => window.scrollTo(0, y)", y)
            page.wait_for_timeout(300)
        page.wait_for_timeout(1200)
        frame.evaluate("window.scrollTo(0, 0)")
        return True
    except Exception as e:
        log(f"  课件 viewer 读取失败: {str(e)[:80]}")
        return False


def run_course(page: Page, session: requests.Session, c: dict,
               deadline_ts: float) -> dict:
    """每轮重进章节页处理一个未完成节点，无论结果都重进刷新状态
    （点节点后章节树 frame 会被 SPA 重建，复用旧引用必
    Frame detached → 整门课中止）。死账节点本轮跳过，防死循环；
    同一节点两轮无进度进展（stall）也跳过——疑似任务点不入账。"""
    stat = {"course": c["name"], "videos": 0, "quizzes": 0,
            "materials": 0, "left": 0,
            "done_pt": None, "total_pt": None, "err": ""}
    dead_kids: set[str] = set()
    fail_counts: dict[str, int] = {}
    last_kid = None
    last_done = None
    stall: dict[str, int] = {}
    try:
        while time.time() < deadline_ts:
            course_url = course_stu_url(session, c)
            for nav_attempt in range(2):
                try:
                    page.goto(course_url, timeout=60000)
                    break
                except Exception as nav_error:
                    message = str(nav_error).lower()
                    transient = any(token in message for token in (
                        "timeout", "net::err_", "err_connection",
                        "navigation interrupted",
                    ))
                    if nav_attempt or not transient:
                        raise
                    log(f"[{c['name']}] 页面导航暂时失败，5 秒后重试一次")
                    page.wait_for_timeout(5000)
            page.wait_for_timeout(4000)
            tree = goto_chapter_tree(page)
            if tree is None:
                log(f"[{c['name']}] 无章节内容，跳过")
                stat["left"] = 0
                return stat
            prog = parse_progress(tree)
            if prog:
                stat["done_pt"], stat["total_pt"] = prog
                log(f"[{c['name']}] 任务点进度 {prog[0]}/{prog[1]}")
            # stall 检测：同一节点上一轮处理过但进度未涨 → 疑似不入账
            if (last_kid is not None and last_done is not None
                    and prog and prog[0] == last_done):
                stall[last_kid] = stall.get(last_kid, 0) + 1
                if stall[last_kid] >= 2:
                    log(f"  节点 {last_kid} 两轮无进度进展，疑似不入账，本轮跳过")
                    dead_kids.add(last_kid)
            last_kid, last_done = None, (prog[0] if prog else None)
            nodes = [n for n in unfinished_nodes(tree)
                     if n["kid"] not in dead_kids]
            stat["left"] = len(nodes)
            if not nodes:
                log(f"[{c['name']}] 本轮无可刷任务点（全部完成或暂不可处理）")
                return stat
            log(f"[{c['name']}] 未完成节点 {len(nodes)} 个")
            if time.time() > deadline_ts:
                log("预算耗尽，退出本轮")
                return stat
            node = nodes[0]
            last_kid = node["kid"]
            log(f"→ 节点 {node['title'][:30]}")
            tree.locator(f'.chapter_item[id="cur{node["kid"]}"]').first.click()
            page.wait_for_timeout(7000)
            video_frames, quiz_frame, material_frames = scan_task_frames(page)
            if not video_frames and quiz_frame is None and not material_frames:
                # iframe 懒加载：最多再等 30s，每 6s 扫一次
                for _ in range(5):
                    page.wait_for_timeout(6000)
                    video_frames, quiz_frame, material_frames = scan_task_frames(page)
                    if video_frames or quiz_frame is not None or material_frames:
                        break
            viewed_this_node = 0
            for mf in material_frames:
                viewed = read_courseware(page, mf, deadline_ts)
                if viewed == "budget":
                    log("预算将尽，退出本轮（课件下轮续看）")
                    return stat
                if viewed:
                    stat["materials"] += 1
                    viewed_this_node += 1
            if viewed_this_node:
                log(f"  课件已打开并浏览 {viewed_this_node} 份（PDF/PPT）")
            if video_frames:
                # 逐个刷完节点内全部视频任务点
                for vf in video_frames:
                    r = watch_video(page, deadline_ts, target_frame=vf)
                    if r == "budget":
                        log("预算将尽，退出本轮（下轮续刷）")
                        return stat
                    if r:
                        stat["videos"] += 1
                    else:
                        n = fail_counts.get(node["kid"], 0) + 1
                        fail_counts[node["kid"]] = n
                        if n >= 2:
                            log("  视频连续启动失败 2 次，记死账")
                            dead_kids.add(node["kid"])
                            break
                    handle_pop_quiz(page)
            # 视频与测验不是互斥分支：job 型任务点（isPassed=false）要求
            # 看完视频还需交节点内测验，elif 结构会让测验永远不被处理
            if video_frames:
                # 长时间挂机后 iframe 可能已重建，重新扫描拿最新测验引用
                _, quiz_frame2, _ = scan_task_frames(page)
                quiz_frame = quiz_frame2 or quiz_frame
            if quiz_frame is not None:
                if quiz_frame.locator(".TiMu").count():
                    solve_quiz(page, quiz_frame)
                    stat["quizzes"] += 1
                elif video_frames:
                    log("  测验无待答题目（已完成/已提交），视频已刷")
                else:
                    log("  测验无待答题目（已完成/已提交），跳过不记死账")
                    dead_kids.add(node["kid"])
            elif not video_frames and not viewed_this_node:
                log("  节点无视频、测验或可读课件，记死账")
                dead_kids.add(node["kid"])
    except Exception as e:
        stat["err"] = str(e)[:120]
        log(f"[{c['name']}] 异常: {stat['err']}")
    return stat


def main() -> None:
    # 班次入口：门禁/轮转/班内硬停的调度决策全在 scheduler.py，
    # 本函数只负责执行（选课 → 刷课 → 记账）
    now = datetime.now(CST)
    rt = load_ledger()
    # 跨班恢复 AI 调用控制状态：个人端点日配额（NIM/CA 省着用）+ 答案缓存
    # （同题跨班零消耗）——日期翻转时 _personal_allow 会自动清零配额
    AI_PERSONAL_USAGE.update(rt.get("nim_usage") or {})
    AI_ANS_CACHE.update(rt.get("ans_cache") or {})
    iso = now.isoformat(timespec="seconds")
    force = force_enabled()
    reason = gate(now, rt, force)
    if reason:
        # 被门拒绝的班次不写账本：last_tick 恒指最近一次「真跑」的班。
        # 否则排队醒来的秒退班会刷新时钟，连锁吞掉后续正常班
        # （08:47 备路班排队 5.5h 醒来秒退 → 14:37 主路午班被 345 分钟门误拦）
        log(reason)
        return
    if force:
        log("force=true，跳过间隔检查，本班强制开刷")
    rt["last_tick"] = iso
    user = os.environ.get("CX_PHONE", "")
    pwd = os.environ.get("CX_PASSWORD", "")
    only = os.environ.get("CX_COURSE", "")  # 指定课程名（试水用）
    if not (user and pwd):
        print("缺少 CX_PHONE / CX_PASSWORD", file=sys.stderr)
        sys.exit(1)
    deadline = shift_deadline(now)
    session = build_session(user, pwd)
    courses = list_courses(session)
    # 人工优先级模式（data/course_priority.txt 可手动编辑）：权重>0 的课程
    # 按数字降序优先刷、0/负数暂停、未列出排尾；文件生效期间飞书静音
    priority = load_priority()
    ensure_priority_file(courses)
    silent = bool(priority)
    todo = pick_courses(rt, courses, now, priority=priority or None)
    if silent:
        log(f"优先级模式生效（{len(priority)} 门已定序）——本轮飞书通知静音")
    if only:
        todo = [c for c in todo if only in c["name"]]
    log(f"到期课程 {len(todo)}/{len(courses)} 门："
        + "、".join(c["name"][:10] for c in todo[:8]))
    results = []
    handled: set[str] = set()
    with sync_playwright() as p:
        b = p.chromium.launch(
            headless=True,
            args=["--mute-audio", "--no-sandbox",
                  "--autoplay-policy=no-user-gesture-required"])
        ctx = b.new_context(user_agent=UA, viewport={"width": 1440, "height": 900})
        ctx.add_cookies(cookies_for_browser(session))
        page = ctx.new_page()
        for c in todo:
            if time.time() > deadline:
                break
            k = c["cid"] + c["clazz"]
            rt["last_try"][k] = iso
            # 刷前快照（账本旧值）：用于「新增完成」判定——只有从未完成
            # 跨越到完成的课才推，历史已完成的课不推
            prev = rt["progress"].get(k) or {}
            prev_done = prev.get("done")
            prev_left = prev.get("left")
            stat = run_course(page, session, c, deadline)
            stat["key"] = k
            results.append(stat)
            handled.add(k)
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
                             or stat["materials"] > 0)
                else:
                    newly = prev_done < stat["done_pt"] or (prev_left or 1) > 0
            if newly:
                stat["newly_finished"] = True
        b.close()
    # 看板快照（全量：本轮结果 + 账本 progress 合并；未到期的课按账本显示）
    results_by_key = {r["key"]: r for r in results}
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
        "updated_at": now.strftime("%Y-%m-%d %H:%M"),
        "videos": sum(r["videos"] for r in results),
        "quizzes": sum(r["quizzes"] for r in results),
        "materials": sum(r["materials"] for r in results),
        # finished 字段被 update_readme.py 渲染依赖，改快照结构须同步检查
        "finished": sum(1 for r in results
                        if r["left"] == 0 and
                        (r["videos"] or r["quizzes"] or r["materials"])),
        "courses": snap_courses,
    }
    os.makedirs("data", exist_ok=True)
    with open("data/status.json", "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=1)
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
    log(f"本轮: 视频 {snap['videos']} 测验 {snap['quizzes']} 课件 {snap['materials']}，"
        f"处理 {len(results)}/{len(courses)} 门")
    # AI 调用控制状态落账：日配额计数 + 答案缓存（跨班复用，同题零消耗）
    rt["nim_usage"] = dict(AI_PERSONAL_USAGE)
    rt["ans_cache"] = dict(AI_ANS_CACHE)
    save_ledger(rt)



if __name__ == "__main__":
    main()
