"""章节测验的页面交互。点击按钮不是提交回执；只在目标测验出现成功状态时计数。"""
from __future__ import annotations

import re
import time
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Error, Frame, Locator, Page
from course_cards import chapter_wrapper
from chapter_ui import work_blocker

WORK_URL = re.compile(r'/work/|doHomeWorkNew', re.I)
SUBMIT = ':is(a,button,input):is(.btnSubmit,[onclick*="btnBlueSubmit"]):visible'
SUBMIT_TEXT = re.compile(r'^\s*(?:提交(?:作业|测验|答案)?|交卷)\s*$')
DIALOG = ':is(.popBottom,.popDiv,.layui-layer-btn,[role=dialog],.modal-footer):visible'
CONFIRM = re.compile(r'^\s*(?:确认提交|确定提交|提交(?:作业|测验|答案)?|确认交卷|交卷|确定|确认)\s*$')
RECEIPT = re.compile(r'^\s*(?:作业|测验|试卷)?(?:已完成|已提交|提交成功|已交卷|交卷成功|待批阅|待批改)[！!。]?\s*$')
TYPE_IDS = {0: 'single', 1: 'multiple', 2: 'blank', 3: 'judgement', 15: 'reading',
            **dict.fromkeys(range(4, 11), 'short')}
TYPE_NAMES = {'单选': 'single', '单项选择': 'single', '多选': 'multiple',
              '多项选择': 'multiple', '判断': 'judgement', '填空': 'blank',
              '简答': 'short', '论述': 'short', '问答': 'short'}


def submit_button(frame: Frame, *, allow_disabled: bool = False) -> Locator | None:
    # 只在当前 work 内查找，不能拿兄弟测验、视频弹题或弹窗中的提交代替。
    for candidate in (frame.locator(SUBMIT),
                      frame.locator('a:visible,button:visible').filter(has_text=SUBMIT_TEXT),
                      frame.locator('input:is([type=button],[type=submit]):visible'
                                    ':is([value="提交"],[value="交卷"],[value="提交作业"])')):
        for el in candidate.all():
            if el.evaluate('''(e, allowDisabled) => !e.closest('.popDiv,.popBottom,[role=dialog],.layui-layer-btn,.modal-footer')
                            && (allowDisabled || !e.matches(':disabled,.disabled,[aria-disabled=true]'))''',
                           allow_disabled, timeout=1000):
                return el
    return None


def quiz_diagnostic(frame: Frame) -> str:
    """只记录控件数量，不输出题干、答案、链接或账号信息。"""
    try:
        return frame.evaluate("""() => {
            const num = sel => document.querySelectorAll(sel).length;
            return `题型标记=${num('input[id^=answertype i],input[name^=answertype i]')} ` +
                   `编辑框=${num('textarea,input[type=text],[contenteditable=true]')} ` +
                   `选项=${num('.TiMu ul li')} 提交控件=${num('.btnSubmit,[onclick*=btnBlueSubmit]')}`;
        }""")
    except Error:
        return '测验页面已切换'


def work_key(f: Frame):
    """忽略签名、加载顺序和 frame 重建。无作业编号时只按当前 frame 区分。"""
    query = {k.lower(): v[0] for k, v in parse_qs(urlsplit(f.url).query).items()}
    if query.get('workid'):
        return (query.get('classid'), query.get('knowledgeid'), query['workid'])
    return f


def chapter_quiz(frame):
    """仅接受章节任务卡中的配套测验，独立作业或需个人创作的任务一律跳过。"""
    if urlsplit(frame.url).path.lower() not in ('/mooc-ans/work/dohomeworknew', '/work/dohomeworknew'):
        return False
    if not chapter_wrapper(frame.parent_frame):
        return False
    try:
        if work_blocker(frame):
            return False
        return not frame.evaluate("""() => {
            const title = [document.title, ...Array.from(document.querySelectorAll(
                'h1,h2,.workTitle,.work-title,.mark_title,.Zy_TItle,.firstUlList'), e => e.innerText)].join(' ');
            return /口语测试|口语作业|口语考试|本人录制|上传录音|录音作答|上传视频|个人作业|实践报告|手写作业|提交附件|上传附件|请朗读|请录音/.test(title)
                || !!document.querySelector('.TiMu input[type=file]:not(.edui-editor input),.TiMu .recordAudio');
        }""")
    except Error:
        return False


def find_works(frames: list[Frame]) -> dict:
    """同一章节可有多份作业，已批阅页也有 .TiMu，绝不能作为待交页。"""
    works = {}
    for f in frames:
        if not chapter_quiz(f):
            continue
        try:
            if (f.locator('.TiMu:visible').count() and not has_receipt(f)
                    and submit_button(f, allow_disabled=True) is not None):
                works.setdefault(work_key(f), f)
        except Error:
            continue
    return works


def reading_parts(q: Locator, passage: str) -> list:
    """阅读理解 15 是大题；每个子题有独立的题干、选项和隐藏答案。"""
    parts = []
    for child in q.locator('.readCompreHensionItem').all():
        if not child.is_visible():
            return []
        text, raw = child.evaluate("""e => [e.querySelector(':scope > .clear')?.innerText.trim(),
            e.querySelector('input[name="readCompreHension-childType"]')?.value]""", timeout=1500)
        if not text or raw not in ('0', '1', '3'):
            return []
        parts.append((child, passage + '\n子题：' + text, TYPE_IDS[int(raw)]))
    return parts


def question_info(q: Locator) -> tuple[str, str]:
    # 结果页可能没有 answertype；一次快照避免对不存在的 input 逐题等 30 秒。
    title, raw = q.evaluate('''q => {
        const head = q.querySelector('.Zy_TItle .clearfix,.Zy_TItle,.firstUlList,.secondUlList,.mark_name');
        const type = q.querySelector('input[id^=answertype i],input[name^=answertype i]');
        return [head?.querySelector('.clearfix')?.innerText || head?.innerText || '', type?.value || q.dataset.type || ''];
    }''', timeout=2000)
    title = re.sub(r'^\s*\d+[。、.]\s*', '', title).strip()
    title = re.sub(r'（\d+\.\d+分?）?', '', title).strip()
    kind = TYPE_IDS.get(int(raw)) if raw.isdigit() else None
    if not kind:
        label = re.search(r'[【\[(（]\s*([^】\])）\s]+?)题?\s*[】\])）]', title)
        kind = TYPE_NAMES.get(label[1]) if label else None
    return title, kind or '?'


def options(q: Locator) -> tuple[list[Locator], list[str]]:
    # 同一 li 里可能既有 label 又有 .after，去掉空行时同步保留正确的点击目标。
    rows, texts = [], []
    for li in q.locator('ul li:visible').all():
        raw = li.evaluate('''li => (li.querySelector('.after')?.innerText ||
            li.querySelector('label:not(.before)')?.innerText || li.innerText || '').trim()''', timeout=1500)
        text = re.sub(r'^[A-Za-z][.、．]\s*', '', raw).strip()
        if text:
            rows.append(li)
            texts.append(text)
    return rows, texts


def _selected(li: Locator) -> bool | None:
    return li.evaluate('''li => {
        const mark = ':checked,[aria-checked=true],.check_answer,.check_answer_dx,.checked,.selected,.on';
        if (li.matches(mark) || li.querySelector(mark)) return true;
        return li.querySelector('input[type=radio],input[type=checkbox],[aria-checked],.num_option[data]') ||
            li.hasAttribute('aria-checked') ? false : null;
    }''', timeout=1500)


def select_options(page: Page, rows: list[Locator], picks: list[int], multiple: bool) -> bool:
    if not picks or any(i < 0 or i >= len(rows) for i in picks) or (not multiple and len(picks) != 1):
        return False
    for idx, li in enumerate(rows):
        selected = _selected(li)
        if (idx in picks and not selected) or (multiple and idx not in picks and selected):
            li.click(timeout=3500)
            page.wait_for_timeout(250)
    # 等待页面异步同步选中标记和隐藏字段。回读阶段不重复点击。
    for attempt in range(7):
        states = [_selected(li) for li in rows]
        if all(state is None or state == (idx in picks) for idx,state in enumerate(states)):
            saved = rows[0].evaluate("""li => {
                const id = li.getAttribute('qid');
                if (!id || !li.querySelector('.num_option[data]')) return null;
                return document.getElementById('answer'+id)?.value ?? null;
            }""", timeout=1500)
            if saved is None:
                return True
            expected = [rows[i].locator('.num_option[data]').first.get_attribute('data', timeout=1000)
                        for i in picks]
            if len(expected)==1 and saved.strip() == expected[0]:
                return True
            if all(len(x)==1 for x in expected) and sorted(re.sub(r'[,，\s]', '', saved)) == sorted(expected):
                return True
        if attempt < 6:
            page.wait_for_timeout(200)
    return False


def editors(q: Locator) -> list[Locator]:
    # .InpDIV 是可点击的占位区，真实 UEditor 每次只显示一个。
    slots = q.locator('.blankItemDiv')
    if slots.count():
        declared = q.locator('input[name^=tiankongsize]').first
        if declared.count() and declared.input_value(timeout=1000) != str(slots.count()):
            return []
        return slots.all()
    # 限定可编辑控件，尤其不能把视频、公式等非编辑器 iframe 当作答案框。
    fields = []
    for el in q.locator('textarea:visible,input[type=text]:visible,iframe:visible,'
                        '[contenteditable=true]:visible').all():
        if el.evaluate('e => e.tagName === "IFRAME"', timeout=1500):
            body = el.content_frame.locator('body[contenteditable=true],body.edui-body-container').first
            if not body.count() or not body.is_editable(timeout=1000):
                continue
            el = body
        if el.is_editable(timeout=1000):
            fields.append(el)
    return fields


def fill_text(q: Locator, fields: list[Locator], answer: str) -> bool:
    parts = [p.strip() for p in answer.split('|')] if len(fields) > 1 else [answer.strip()]
    if not fields or len(parts) != len(fields) or not all(parts):
        return False
    for el, text in zip(fields, parts):
        if el.evaluate("e => e.matches('.blankItemDiv')", timeout=1500):
            opener = el.locator('.InpDIV:visible').first
            if opener.count():
                opener.click(timeout=3000)
            # 必须在本空内解析，切换到下一空会隐藏上一空。
            body = el.locator('.textDIV iframe[id^=ueditor_]').first.content_frame.locator('body')
            body.wait_for(state='visible', timeout=3000)
            if not body.is_editable(timeout=1500):
                return False
            el = body
        el.fill(text, timeout=3000)
        el.dispatch_event('change', timeout=1500)
        el.blur(timeout=1500)
        value = el.evaluate('e => e.value ?? e.innerText', timeout=1500)
        if ' '.join(value.split()) != ' '.join(text.split()):
            return False
    save = q.locator('[onclick*=saveQuestion]:visible').first
    if save.count():
        save.click(timeout=3000)
    return True


def has_receipt(f: Frame) -> bool:
    # 题干/选项里恰好写着“已完成”不算回执。
    for mark in f.get_by_text(RECEIPT).all():
        if mark.is_visible() and mark.evaluate('e => !e.closest(".TiMu")', timeout=1000):
            return True
    return False


def _confirm(f: Frame) -> Locator | None:
    # 实测 top.workPop 的 #popok 才是确认，蓝色 #popno 反而是取消。
    popup = f.locator('#workpop:visible').first
    if popup.count():
        message = popup.locator('#popcontent').first
        if message.count():
            text = message.inner_text(timeout=1000)
            if re.search('未做完|未答|未完成|未作答|漏答|还剩|尚未填写', text):
                cancel = popup.locator('#popno:visible').filter(has_text=re.compile(r'^\s*取消\s*$')).first
                if cancel.count():
                    cancel.click(timeout=1500)
                raise ValueError('平台提示仍有未答题，停止交卷')
            ok = popup.locator('#popok:visible').filter(has_text=CONFIRM).first
            if re.search('提交|交卷', text) and ok.count():
                return ok
        return None
    buttons = f.locator(DIALOG).locator('a:visible,button:visible,[role=button]:visible')
    for el in buttons.filter(has_text=CONFIRM).all():
        if el.evaluate("""e => /未做完|未答|未完成|未作答|漏答/.test(
                e.closest('.popDiv,[role=dialog],.layui-layer,.modal')?.innerText || '')""", timeout=1000):
            raise ValueError('平台提示仍有未答题，停止交卷')
        # 父页面可能还有不相关的“确定”弹窗。
        if el.inner_text(timeout=1000).strip() in ('确定', '确认'):
            if not el.evaluate('''e => /提交|交卷/.test(e.closest(
                    '.popDiv,[role=dialog],.layui-layer,.modal')?.innerText || '')''', timeout=1000):
                continue
        if el.is_enabled(timeout=1000):
            return el
    return None


def _matching_result(target, original):
    if target is None or target.is_detached():
        return False
    current = work_key(target)
    if isinstance(original, tuple) and isinstance(current, tuple):
        if any(a and b and a != b for a, b in zip(original, current)):
            return False
    return has_receipt(target)


def _submission_blocked(frame):
    # 只读可见反馈，不采集题目、答案、链接或验证码。
    return frame.evaluate("""() => {
        const hints = ['提交失败','请刷新页面后重试','请完成验证','验证码错误','作业已截止','请先完成作答'];
        const notices = document.querySelectorAll('#popcontent,.toast,.popDiv,[role=alert],.layui-layer-content');
        for(const el of notices) {
            if(!el.getClientRects().length || el.closest('.TiMu')) continue;
            const hint = hints.find(h => el.innerText.includes(h));
            if(hint) return hint;
        }
        return null;
    }""")


def submit_quiz(page: Page, frame: Frame, timeout: float = 25) -> bool:
    """点击一次主按钮、至多一次弹窗，等待目标 work 内的提交回执。"""
    if not chapter_quiz(frame):
        return False
    for _ in range(10):
        btn = submit_button(frame)
        if btn is not None:
            break
        page.wait_for_timeout(300)
    else:
        print("  提交入口仍不可用：" + quiz_diagnostic(frame), flush=True)
        return False
    if has_receipt(frame):
        return False
    chain = [frame]
    while chain[-1].parent_frame is not None:
        chain.append(chain[-1].parent_frame)
    # 限定到原 iframe 的宿主，不能用别的已完成作业作为本次回执。
    siblings = set(page.frames)
    parent = frame.parent_frame
    original = work_key(frame)
    wrapper = parent.frame_element()
    # 仅观察提交前就已确定的任务卡，其他作业的完成状态不是本卷回执。
    card = wrapper.evaluate_handle("e => e.closest('.ans-attach-ct')")
    if not chapter_quiz(frame):
        return False
    btn.click(timeout=4000, no_wait_after=True)
    deadline = time.monotonic() + timeout
    confirmed = False
    while time.monotonic() < deadline:
        try:
            target = frame
            if frame.is_detached():
                replacements = [f for f in page.frames if f not in siblings and WORK_URL.search(f.url)
                                and f.parent_frame is parent]
                target = replacements[0] if len(replacements) == 1 else None
            if _matching_result(target, original):
                return True
            if card.evaluate("e => !!e && e.isConnected && e.classList.contains('ans-job-finished')"):
                print('  原测验任务卡已转为完成', flush=True)
                return True
            for f in (target, page.main_frame):
                if f and not f.is_detached():
                    hint = _submission_blocked(f)
                    if hint:
                        print(f'  平台交卷提示：{hint}，不重试', flush=True)
                        return False
            if not confirmed:
                for f in chain:
                    if f.is_detached():
                        continue
                    ok = _confirm(f)
                    if ok is not None:
                        confirmed = True  # 导航时即使 click 抛错也不再重复点击
                        ok.click(timeout=3000, no_wait_after=True)
                        break
        except Error:
            # 交卷常伴随 work 页面导航，等新文档稳定后再检查。
            pass
        page.wait_for_timeout(250)
    print("  等待提交回执超时：" + ("已尝试弹窗确认" if confirmed else "未发现匹配的确认弹窗"), flush=True)
    return False
