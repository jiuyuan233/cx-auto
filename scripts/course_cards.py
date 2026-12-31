"""章节分页、任务卡筛选与标准 HTML5 音视频播放。只使用页面正常交互。"""
import time
from urllib.parse import urlsplit
from playwright.sync_api import Error


TABS = '.prev_ul li[id^=dct]'


def card_pages(page, deadline):
    tabs = page.locator(TABS)
    ids = tabs.evaluate_all('els => els.map(e => e.id).filter(id => /^dct[0-9]+$/.test(id))')
    if not ids:
        yield 1, 1
        return
    for number, name in enumerate(dict.fromkeys(ids), 1):
        if time.time() >= deadline:
            return
        tab = page.locator(f'.prev_ul li#{name}').first
        if not tab.evaluate("e=>e.classList.contains('active')", timeout=3000):
            tab.click(timeout=5000)
            page.locator(f'.prev_ul li#{name}.active').wait_for(timeout=5000)
            page.wait_for_timeout(5000)
        yield number, len(ids)


def pending_card(frame):
    """卡片容器的完成类比图标 aria-label 更可靠，后者在真实页面会滞后。"""
    if not frame.parent_frame:
        return True
    try:
        owner = frame.frame_element()
        return owner.evaluate('''e => {
            const card = e.closest('.ans-attach-ct');
            if (!card) return true;
            return !!card.querySelector('.ans-job-icon') && !card.classList.contains('ans-job-finished');
        }''')
    except Error:
        return False


MODULES = {
    'video': 'video', 'insertvideo': 'video', 'audio': 'audio', 'insertaudio': 'audio',
    'pdf': 'pdf', 'ppt': 'pdf', 'document': 'pdf', 'doc': 'pdf', 'office': 'pdf',
    'read': 'reading', 'reading': 'reading', 'book': 'reading', 'ebook': 'reading',
    'article': 'reading', 'text': 'reading', 'image': 'reading', 'picture': 'reading',
    'insertbbs': '讨论需本人参与', 'bbs': '讨论需本人参与', 'discussion': '讨论需本人参与',
    'live': '直播需本人参与', 'exam': '考试需本人完成', 'questionnaire': '问卷需本人确认',
    'survey': '问卷需本人确认', 'vote': '投票需本人确认', 'sign': '签到需本人参与',
    'work': 'work', 'quiz': 'work', 'homework': 'work',
}


def media_cards(page, issues=None):
    cards = {'video': [], 'audio': [], 'pdf': [], 'reading': []}
    for frame in page.frames:
        path = urlsplit(frame.url).path.lower()
        if '/ananas/modules/' not in path:
            continue
        module = path.split('/ananas/modules/', 1)[1].split('/')[0]
        kind = MODULES.get(module)
        if kind == 'work' or not pending_card(frame):
            continue
        if kind in cards:
            cards[kind].append(frame)
        elif issues is not None:
            safe_name = module if module.isascii() and module.isalnum() and len(module) <= 24 else 'other'
            issues[kind or f'待识别任务模块 {safe_name}'] += 1
    return cards


def play_media(page, frame, kind, deadline, max_seconds=7200):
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
        last = -1
        while time.time() < min(deadline, start + max_seconds):
            state = media.evaluate('''e=>({t:e.currentTime, duration:Number.isFinite(e.duration)?e.duration:0,
                ended:e.ended, paused:e.paused, error:!!e.error})''', timeout=3500)
            if state['error']:
                return False
            if state['ended']:
                page.wait_for_timeout(1800)
                return True
            if state['t'] > last + 0.2:
                last, changed = state['t'], time.time()
            elif time.time() - changed > (25 if state['paused'] else 65):
                print('  媒体暂停或停滞，保留进度并继续其他任务', flush=True)
                return False
            remaining = state['duration'] - state['t']
            print(f"  {kind} {state['t']:.0f}/{state['duration']:.0f}s", flush=True)
            page.wait_for_timeout(int(1000 * max(0.2, min(15, remaining + 0.4 if remaining > 0 else 3,
                                                           deadline - time.time()))))
        return 'budget' if time.time() >= deadline else False
    except Error:
        return False
    finally:
        try:
            media.evaluate('e=>{if(!e.paused && !e.ended)e.pause()}', timeout=1500)
        except Error:
            pass
