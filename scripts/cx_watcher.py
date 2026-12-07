# -*- coding: utf-8 -*-
"""cx_watcher.py — 超星学习通 GitHub Actions 挂机刷课主模块。

机制结论（2026-12-02 本地实证，见 _explore 探索记录）：
- 心跳由超星页面自身前端 JS 上报，本模块只负责让 <video> 保持 playing
  （play + muted + 防暂停），时长自然入账——不自造心跳协议。
- 章节 DOM：.chapter_item[title=xxx]，完成状态看同块内 .catalog_state
  是否含 icon_yiwanc（已完）；未完成节点 onclick="toOld(cid,knowledgeid,...)"
- 点节点 → knowledge/cards 卡片页 iframe → 深层 iframe：
  video 在 ananas/modules/video 内 <video> 元素；
  章节测验在 work iframe，题目 .TiMu（选择器依据 ocs.user.js:19468-19544）。
- 每次点节点后 iframe 全部重建，必须重新枚举 frames（Frame detached 实测）。

答题选择器（ocs.user.js 实证）：
- 题目根 .TiMu；题干 .Zy_TItle .clearfix / .firstUlList / .secondUlList
- 选项 ul li .after / ul li label:not(.before)；题型 input[id^="answertype"]
- 题型映射（ocs.user.js:19701）：0=单选 1=多选 3=判断 [2,4..10]=填空
- 弹题 .ans-videoquiz-opt label
"""
from __future__ import annotations

import base64
import json
import os
import re

import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import requests
from playwright.sync_api import Frame, Page, sync_playwright

AES_KEY = b"u2oh6Vu^HWe4_AES"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36")

# 运行控制：单班长跑 5.5 小时（用户 2026-12-05 拍板）——一天 2 班覆盖
# 白天窗口，长视频（燃气 44min/高数 47min）单班吞掉不再跨班
RUN_BUDGET_MIN = int(os.environ.get("RUN_BUDGET_MIN", "330"))
CST = timezone(timedelta(hours=8))
NIGHT_START = (21, 0)    # 北京时间 21:00 后不刷（用户 2026-12-05 提前）
MORNING_START = (8, 15)  # 08:15 前不刷
DEDUP_WINDOW_MIN = 15    # 距上次运行 <15 分钟的班次空转退出（pa pushed 记账思路）
RUNTIME_PATH = "data/runtime.json"
PUSH_FILE = "/tmp/push-message.txt"
COURSE_RETRY_MIN = 45    # 单门课两次尝试最小间隔（班周期 ~95 分钟，实际靠排序轮转）
VIDEO_MAX_SEC = int(os.environ.get("VIDEO_MAX_SEC", "7200"))
WATCH_INTERVAL = 30
PER_VIDEO_POLL = 15

_type_map = {0: "single", 1: "multiple", 3: "judgement"}


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# 登录（照搬 pa_deploy/scripts/study_collector.py 已验证实现）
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
        return None  # 无章节内容的课（首跑实证 5 门），正常路径不计 err
    page.wait_for_timeout(2000)
    return tree


def parse_progress(tree: Frame) -> tuple[int, int] | None:
    """章节树头部「已完成任务点: x/y」（实证 HTML：数字被 <span> 隔开，
    先剥标签再匹配）。"""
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
    """videojs API 触发播放（裸 video.play() 在 preload=none 时被吞，
    videojs 实证有效），挂机到 ended。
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
def ai_answer(question: str, options: list[str]) -> str | None:
    """返回答案文本（单/多选用逗号连接，判断题返回选项原文）；失败返回 None。
    无选项（简答/填空）走简答 prompt（job 型节点的问卷/简答题实证）。"""
    base = os.environ.get("AI_BASE_URL", "http://127.0.0.1:18900/v1")
    model = os.environ.get("AI_MODEL", "gpt-4o-mini")
    if options:
        opts = "\n".join(f"{chr(65 + i)}. {o}" for i, o in enumerate(options))
        prompt = (f"回答以下题目。只输出答案字母（多选用逗号分隔，如 A,C）；"
                  f"若是判断题输出选项原文。\n题目：{question}\n{opts}")
    else:
        prompt = (f"用 2-3 句话简短回答以下简答题，内容通顺合理即可，"
                  f"不要输出字母选项。\n题目：{question}")
    try:
        r = requests.post(f"{base}/chat/completions", timeout=60, json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
        }, headers={"Authorization": "Bearer local"})
        data = r.json()
        return (data["choices"][0]["message"]["content"] or "").strip()
    except Exception as e:
        log(f"  AI 调用失败: {str(e)[:80]}")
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
        ans = ai_answer(title, opts if kind != "completion" else [])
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
                        label = lis.nth(p).locator("label:not(.before)").first
                        label.click(timeout=4000)
                        page.wait_for_timeout(300)
                filled += 1
            elif kind == "completion":
                filled_now = False
                # 通道1：textarea（OCS 19536-19538 同款）
                ta = q.locator("textarea").first
                if ta.count():
                    ta.fill(ans[:800])
                    filled_now = True
                # 通道2：富文本编辑器 iframe（UEditor，doHomeWorkNew 简答题，
                # OCS 19539-19541 同款 contentDocument.body.innerHTML）
                ifrs = q.locator("iframe")
                for k in range(ifrs.count()):
                    try:
                        cf = ifrs.nth(k).element_handle().content_frame()
                        if cf is not None:
                            cf.evaluate(
                                "a => { if (document.body) "
                                "document.body.innerHTML = a; }", ans[:800])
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
    # 提交（保守：按钮存在才点，确认弹窗跟随）
    submitted = False
    for f in page.frames:
        try:
            btn = f.locator("text=/^提交/").first
            if btn.count():
                btn.click(timeout=3000)
                page.wait_for_timeout(2000)
                for f2 in page.frames:
                    try:
                        ok = f2.locator("text=/^确定/").first
                        if ok.count():
                            ok.click(timeout=2000)
                            submitted = True
                            break
                    except Exception:
                        continue
                break
        except Exception:
            continue
    state = "已提交" if submitted else "已填写未提交（无提交按钮）"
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
def scan_task_frames(page: Page) -> tuple[list[Frame], Frame | None]:
    """枚举卡片页 iframe：全部 video frame / 测验 frame。

    实证（2026-12-02 diag_multi_video）：一个节点可含多个视频任务点
    （「建筑节能」卡片页有 2 个 video iframe）——只刷第一个会让节点
    永不点亮、反复重刷同一视频（Run #2 重复 8 遍的根因）。
    懒加载与测验判定依据 diag_quiz_done：work frame 已提交时无 .TiMu，
    URL 特征放宽，由调用方二次区分。"""
    video_frames: list[Frame] = []
    quiz_frame = None
    for f in page.frames:
        try:
            u = f.url
            if "video" in u and f.locator("video").count():
                video_frames.append(f)
            elif re.search(r"/work/|/exam-ans/|doHomeWorkNew|work/view", u):
                quiz_frame = f
        except Exception:
            continue
    return video_frames, quiz_frame


def run_course(page: Page, session: requests.Session, c: dict,
               deadline_ts: float) -> dict:
    """每轮重进章节页处理一个未完成节点，无论结果都重进刷新状态
    （首跑实证：点节点后章节树 frame 会被 SPA 重建，复用旧引用必
    Frame detached → 整门课中止）。死账节点本轮跳过，防死循环；
    同一节点两轮无进度进展（stall）也跳过——疑似任务点不入账。"""
    stat = {"course": c["name"], "videos": 0, "quizzes": 0, "left": 0,
            "done_pt": None, "total_pt": None, "err": ""}
    dead_kids: set[str] = set()
    fail_counts: dict[str, int] = {}
    last_kid = None
    last_done = None
    stall: dict[str, int] = {}
    try:
        while time.time() < deadline_ts:
            page.goto(course_stu_url(session, c), timeout=60000)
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
            video_frames, quiz_frame = scan_task_frames(page)
            if not video_frames and quiz_frame is None:
                # iframe 懒加载循环等待（Run#20 实证：二次 8s 仍不够，
                # 心理课 5 视频节点 >15s 才出 → 5 视频全被误判死账；
                # 最多再等 30s，每 6s 扫一次）
                for _ in range(5):
                    page.wait_for_timeout(6000)
                    video_frames, quiz_frame = scan_task_frames(page)
                    if video_frames or quiz_frame is not None:
                        break
            if video_frames:
                # 逐个刷完节点内全部视频任务点（diag_multi_video 实证）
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
            # 视频与测验不再是互斥分支：job 型任务点（diag_psych5 实证
            # isPassed=false + OCS 19246 行 attachment.job 分类）要求
            # 看完视频还需交节点内测验，elif 结构会让测验永远不被处理
            if video_frames:
                # 长时间挂机后 iframe 可能已重建，重新扫描拿最新测验引用
                _, quiz_frame2 = scan_task_frames(page)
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
            elif not video_frames:
                log("  节点无视频无测验（纯文档节点），记死账")
                dead_kids.add(node["kid"])
    except Exception as e:
        stat["err"] = str(e)[:120]
        log(f"[{c['name']}] 异常: {stat['err']}")
    return stat


def load_runtime() -> dict:
    try:
        rt = json.load(open(RUNTIME_PATH, encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        rt = {}
    for k in ("last_try", "last_ok", "errors", "pushed", "progress"):
        rt.setdefault(k, {})
    return rt


def save_runtime(rt: dict) -> None:
    os.makedirs("data", exist_ok=True)
    with open(RUNTIME_PATH, "w", encoding="utf-8") as f:
        json.dump(rt, f, ensure_ascii=False, indent=1)


def parse_iso(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def due_courses(rt: dict, courses: list[dict], now: datetime) -> list[dict]:
    """tick 决策（pa due_collectors 同思路，纯函数可离线验证）：
    单门课距上次尝试 < COURSE_RETRY_MIN 分钟 → 跳过（失败不烧风控）；
    到期的按「有错误优先、最久未试优先」排序——预算内刷不完的公平轮转。"""
    items = []
    for c in courses:
        k = c["cid"] + c["clazz"]
        last = parse_iso(rt.get("last_try", {}).get(k))
        gap = (now - last).total_seconds() / 60 if last else 10 ** 9
        if gap < COURSE_RETRY_MIN:
            continue
        items.append((0 if k in rt.get("errors", {}) else 1, -gap, c))
    items.sort(key=lambda t: (t[0], t[1]))
    return [t[2] for t in items]


def recent_watch_active() -> bool:
    """dispatch 侧保护（外部定时器/多触发源时代的第一道门）：
    最近一次 cx-watch run 仍在运行/排队 → 本班秒退，任何触发源
    （cron-job.org/cron/手动）都无法重复派班造成堆积。
    查询失败时放行（宁可偶尔重复，不可全停）。"""
    token = os.environ.get("GH_TOKEN", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not (token and repo):
        return False
    try:
        r = requests.get(
            f"https://api.github.com/repos/{repo}"
            f"/actions/workflows/cx-watch.yml/runs?per_page=1",
            headers={"Authorization": f"Bearer {token}"}, timeout=30)
        last = (r.json().get("workflow_runs") or [{}])[0]
        return last.get("status") in ("in_progress", "pending",
                                      "queued", "waiting")
    except Exception as e:
        log(f"最近 run 查询失败（放行）: {str(e)[:60]}")
        return False


def main() -> None:
    # tick 门禁改账本驱动（pa 同思路）：所有决策读 data/runtime.json，
    # 夜间跳过 / 去重空转 / 到期课程调度 / 通知记账补发，班次本身无状态
    now = datetime.now(CST)
    rt = load_runtime()
    iso = now.isoformat(timespec="seconds")
    cur = (now.hour, now.minute)
    if cur >= NIGHT_START or cur < MORNING_START:
        log(f"北京时间 {now:%H:%M} 夜间时段（21:00-08:15），本班次跳过")
        rt["last_tick"] = iso
        save_runtime(rt)
        return
    last_tick = parse_iso(rt.get("last_tick"))
    if last_tick and (now - last_tick).total_seconds() / 60 < DEDUP_WINDOW_MIN:
        log(f"距上一班仅 {(now - last_tick).total_seconds() / 60:.0f} 分钟"
            f"（<{DEDUP_WINDOW_MIN}），本班次空转退出")
        rt["last_tick"] = iso
        save_runtime(rt)
        return
    rt["last_tick"] = iso
    # dispatch 侧保护：上一班仍在运行/排队 → 本班秒退（外部定时器
    # （cron-job.org）/cron/手动多触发源时代的防重复防堆积核心门）
    if recent_watch_active():
        log("最近一班 cx-watch 仍在运行或排队，本班秒退")
        save_runtime(rt)
        return
    user = os.environ.get("CX_PHONE", "")
    pwd = os.environ.get("CX_PASSWORD", "")
    only = os.environ.get("CX_COURSE", "")  # 指定课程名（试水用）
    if not (user and pwd):
        print("缺少 CX_PHONE / CX_PASSWORD", file=sys.stderr)
        sys.exit(1)
    # 班内硬停（用户 2026-12-05：21:00 强制停止全部刷课，只留夜间接力棒）：
    # deadline 取「预算耗尽」与「当日 21:00」的较早者——班次启动晚于
    # 预算窗口时也会在 21:00 整被截断，绝不越线
    stop = now.replace(hour=21, minute=0, second=0, microsecond=0)
    deadline = min(time.time() + RUN_BUDGET_MIN * 60, stop.timestamp())
    session = build_session(user, pwd)
    courses = list_courses(session)
    todo = due_courses(rt, courses, now)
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
            # 刷前状态快照（账本旧值）：用于判定「新增完成」——只有从
            # 未完成跨越到完成的课才推（用户 2026-12-03 口径：推新增，
            # 历史已完成的课首班不推）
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
                                 "done": stat["done_pt"], "total": stat["total_pt"]}
            # 新增完成判定：本次刷到 done==total（非 0）且从未推送过。
            # 首见即完成（账本无历史）须有本班刷动量——空跑发现历史完成
            # 的课不算新增（首班 3 条补账教训，用户 2026-12-03 纠正口径）；
            # 跨班补发：上次已知 done < 本次 done 且已到 total（上一班
            # 刷完最后一批但预算耗尽未通知的场景）
            newly = False
            if (stat["left"] == 0 and stat["total_pt"]
                    and stat["done_pt"] == stat["total_pt"]
                    and k not in rt["pushed"]):
                if prev_done is None:
                    newly = stat["videos"] > 0 or stat["quizzes"] > 0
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
                                 "left": prog.get("left"),
                                 "done_pt": prog.get("done"),
                                 "total_pt": prog.get("total"),
                                 "err": "" if prog else "本轮预算未及"})
    snap = {
        "updated_at": now.strftime("%Y-%m-%d %H:%M"),
        "videos": sum(r["videos"] for r in results),
        "quizzes": sum(r["quizzes"] for r in results),
        # update_readme.py 依赖此字段（Run#20 KeyError 教训：重构快照结构
        # 时必须同步检查渲染脚本的字段依赖）
        "finished": sum(1 for r in results
                        if r["left"] == 0 and (r["videos"] or r["quizzes"])),
        "courses": snap_courses,
    }
    os.makedirs("data", exist_ok=True)
    with open("data/status.json", "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=1)
    # 通知（用户 2026-12-03 口径：推「新增完成」的科目——本班刷完的
    # 或跨班刷完但未通知过的；历史已完成的课首班不推，永不重复）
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
    if msgs:
        with open(PUSH_FILE, "w", encoding="utf-8") as f:
            f.write("\n".join(msgs))
        log(f"待推内容 {len(msgs)} 条 → {PUSH_FILE}")
    else:
        log("常规成功静默轮，无待推内容")
    log(f"本轮: 视频 {snap['videos']} 测验 {snap['quizzes']}，"
        f"处理 {len(results)}/{len(courses)} 门")
    save_runtime(rt)



if __name__ == "__main__":
    main()