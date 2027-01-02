"""章节分页、任务卡筛选与标准 HTML5 音视频播放。只使用页面正常交互。"""
import time
from urllib.parse import parse_qs, urlsplit
from playwright.sync_api import Error


TABS = '.prev_ul li[id^=dct], li[id^=dct][onclick*="changeDisplayContent"]'


def navigation_changed(exc):
    message = str(exc).lower()
    return any(text in message for text in (
        'execution context was destroyed', 'cannot find context with specified id',
        'frame was detached', 'frame has been detached', 'most likely because of a navigation',
        'unable to retrieve content because the page is navigating'))


def wait_for_chapter(page, kid, deadline):
    """只读取 URL 直到脱离目录页。导航重建时只重试观察，不重复点击章节。"""
    stop = min(deadline, time.time() + 32)
    while time.time() < stop:
        try:
            for frame in page.frames:
                url = urlsplit(frame.url)
                path = url.path.rstrip('/')
                if not path.endswith(('/knowledge/cards', '/mycourse/studentstudy')):
                    continue
                query = {k.lower(): v[0] for k,v in parse_qs(url.query).items()}
                current = query.get('knowledgeid') or query.get('chapterid')
                if current and current != str(kid):
                    continue
                if frame.evaluate("() => !!document.body && document.readyState !== 'loading'"):
                    return True
        except Error as exc:
            if not navigation_changed(exc):
                raise
        page.wait_for_timeout(250)
    return False


def page_ids(page):
    for attempt in range(5):
        try:
            ids = page.locator(TABS).evaluate_all(
                'els => els.map(e => e.id).filter(id => /^dct[0-9]+$/.test(id))')
            return sorted(set(ids), key=lambda name: int(name[3:]))
        except Error as exc:
            if attempt == 4 or not navigation_changed(exc):
                raise
            page.wait_for_timeout(250)


def _ready_cards(page):
    for f in page.frames:
        if '/knowledge/cards' not in urlsplit(f.url).path:
            continue
        try:
            if f.parent_frame and not f.frame_element().is_visible():
                continue
            if f.evaluate("() => document.readyState === 'complete' && !!document.body"):
                return True
        except Error:
            continue
    return False


def chapter_shell(page):
    return (urlsplit(page.url).path.rstrip('/').endswith('/mycourse/studentstudy')
            and page.evaluate("() => document.readyState === 'complete' && !!document.body"))


def _ready_page(page):
    if any('/knowledge/cards' in urlsplit(f.url).path for f in page.frames):
        return _ready_cards(page)
    return chapter_shell(page)


def wait_for_body(page, deadline):
    # 单页的 dct1 常被 CSS 隐藏，正文独立加载，不等按钮出现。
    for _ in range(40):
        if time.time() >= deadline:
            return False
        try:
            if _ready_page(page):
                return True
        except Error as exc:
            if not navigation_changed(exc):
                raise
        page.wait_for_timeout(400)
    return False


def card_pages(page, deadline):
    """目录无任务数的章节也按顺序访问。切换后重读页签，兼容异步增加的 2、3 页。"""
    visited = set()
    while time.time() < deadline:
        ids = page_ids(page)
        if not ids and not visited:
            # 没有数字导航的单页章节，仍要等待网页本身加载。
            if not wait_for_body(page, deadline):
                print('  单页章节正文未就绪，留待复核', flush=True)
                return
            page.wait_for_timeout(2500)
            if page_ids(page):
                continue
            if time.time() >= deadline:
                return
            yield 1, 1
            visited.add('dct1')
            continue
        pending = [name for name in ids if name not in visited]
        if not pending:
            return
        name = pending[0]
        visited.add(name)
        tab = page.locator(f'li#{name}:visible').first
        try:
            active = page.locator(f'li#{name}.active')
            if len(ids) > 1 and not active.count():
                tab.wait_for(state='visible', timeout=4000)
                tab.click(timeout=5000)
                active.first.wait_for(state='attached',timeout=8000)
                page.wait_for_timeout(1200)
            if not wait_for_body(page, deadline):
                print(f'  页签 {name} 正文未加载，继续下一页',flush=True)
                continue
            # 只有平台页面自然加载，不请求任何进度接口。
            page.wait_for_timeout(3800)
            if time.time() >= deadline:
                return
            if not wait_for_body(page, deadline) or (len(page_ids(page)) > 1 and not active.count()):
                print(f'  页签 {name} 未稳定，继续下一页',flush=True)
                continue
        except Error as exc:
            print(f'  页签 {name} 切换失败 {type(exc).__name__}，继续下一页',flush=True)
            continue
        yield ids.index(name)+1, len(ids)


def pending_card(frame):
    """卡片容器的完成类比图标 aria-label 更可靠，后者在真实页面会滞后。"""
    if not frame.parent_frame or not urlsplit(frame.parent_frame.url).path.rstrip('/').endswith('/knowledge/cards'):
        return False
    try:
        if frame.parent_frame.parent_frame and not frame.parent_frame.frame_element().is_visible():
            return False
        owner = frame.frame_element()
        return owner.evaluate('''e => {
            const card = e.closest('.ans-attach-ct');
            if (!card) return false;
            return !!card.querySelector('.ans-job-icon') && !card.classList.contains('ans-job-finished');
        }''')
    except Error:
        return False


def chapter_wrapper(frame):
    return bool(frame and '/ananas/modules/work/' in urlsplit(frame.url).path.lower()
                and pending_card(frame))


MODULES = {
    'video': 'video', 'insertvideo': 'video',
    'pdf': 'pdf', 'ppt': 'pdf', 'document': 'pdf', 'doc': 'pdf', 'office': 'pdf',
    'read': 'reading', 'reading': 'reading', 'book': 'reading', 'ebook': 'reading',
    'article': 'reading', 'text': 'reading', 'image': 'reading', 'picture': 'reading',
}


def media_cards(page, issues=None):
    cards = {'video': [], 'audio': [], 'pdf': [], 'reading': []}
    for frame in page.frames:
        path = urlsplit(frame.url).path.lower()
        if '/ananas/modules/' not in path:
            continue
        module = path.split('/ananas/modules/', 1)[1].split('/')[0]
        kind = MODULES.get(module)
        if module in ('audio','insertaudio') and issues is not None and pending_card(frame):
            issues['独立音频（范围外，未播放）'] += 1
        if kind in cards and pending_card(frame):
            cards[kind].append(frame)
    return cards


def play_media(page, frame, kind, deadline, max_seconds=0):
    """只启动一个播放器，按实际 ended 事件计数。超时、暂停或停滞时退出。"""
    if kind not in ('audio', 'video'):
        raise ValueError(kind)
    if time.time() >= deadline:
        return 'budget'
    media = frame.locator(f'{kind}.vjs-tech').first
    if not media.count():
        media = frame.locator(kind).first
    try:
        media.wait_for(state='attached', timeout=8000)
        if frame.parent_frame:
            frame.frame_element().scroll_into_view_if_needed(timeout=3500)
        media.evaluate('''el => {
            el.muted = true;
            el.playbackRate = 1;
            const pl = window.videojs?.getPlayers?.()[el.closest('.video-js')?.id];
            const task = pl ? pl.play() : el.play();
            task?.catch(()=>{});
        }''', timeout=4000)
        start = changed = time.time()
        last_log = 0
        last = -1
        stop = min(deadline, start+max_seconds) if max_seconds > 0 else deadline
        while time.time() < stop:
            state = media.evaluate('''e=>({t:e.currentTime, duration:Number.isFinite(e.duration)?e.duration:0,
                ended:e.ended, paused:e.paused, error:!!e.error})''', timeout=3500)
            if state['error']:
                return False
            if state['ended']:
                page.wait_for_timeout(1800)
                return True
            if state['t'] > last + 0.2:
                last, changed = state['t'], time.time()
            elif time.time() - changed >= (20 if state['paused'] else 45):
                print('  媒体暂停或停滞，保留进度并继续其他任务', flush=True)
                return False
            remaining = state['duration'] - state['t']
            if time.time()-last_log >= 60 or remaining < 5:
                print(f"  {kind} {state['t']:.0f}/{state['duration']:.0f}s", flush=True)
                last_log = time.time()
            page.wait_for_timeout(int(1000 * max(0.2, min(5, remaining + 0.4 if remaining > 0 else 3,
                                                           deadline - time.time()))))
        return 'budget' if time.time() >= deadline else False
    except Error:
        return False
    finally:
        try:
            media.evaluate('e=>{if(!e.paused && !e.ended)e.pause()}', timeout=1500)
        except Error:
            pass
