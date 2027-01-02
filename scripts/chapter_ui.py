"""章节目录、教师状态和课件正文的识别。仅用页面可见的原生控件。"""
import re
import time
from urllib.parse import urlsplit

from playwright.sync_api import Error, TimeoutError as PlaywrightTimeout

EMPTY = re.compile(r'^\s*(?:暂无章节(?:内容)?|暂无课程章节|该课程暂无章节(?:内容)?)[。！!]?\s*$')
BLOCKED = ('教师未创建完成该测验', '教师尚未发布', '测验尚未发布', '测验未创建完成',
           '已截止', '未开放', '已过期', '需本人验证', '未到开放时间', '不可作答')
DOC_ERRORS = ('文件已删除', '文件不存在', '资源已删除', '文档转换失败', '文件转换失败',
              '暂不支持预览', '无权限查看', '转码失败', '文档转换中', '正在转换')


def empty_catalog(page):
    for f in page.frames:
        if not urlsplit(f.url).path.rstrip('/').endswith('/mycourse/studentcourse'):
            continue
        try:
            if not f.locator('.chapter_item').count() and f.get_by_text(EMPTY).first.is_visible():
                return True
        except Error:
            continue
    return False


def open_node(page, tree, kid):
    """只在点击前检查阶段重试。实际点击后即使页面跳转超时也不重复点击。"""
    row = tree.locator(f'.chapter_item[id="cur{kid}"]:visible').first
    try:
        row.wait_for(state='visible', timeout=8000)
    except PlaywrightTimeout:
        return False
    if row.locator('.icon_yiwanc').count() or row.get_attribute('aria-disabled') == 'true':
        return False
    title = row.locator('.catalog_name .clicktitle:visible, .catalog_name:visible').last
    for target in (title, row):
        if not target.count():
            continue
        try:
            target.evaluate("e=>e.scrollIntoView({block:'center', inline:'nearest'})", timeout=2500)
            target.click(trial=True, timeout=4500)
        except PlaywrightTimeout:
            continue
        target.click(timeout=10000, no_wait_after=True)
        return True
    return False


def work_blocker(f):
    # 只读题目之外的可见提示，避免把题干里的“已截止”误判成平台限制。
    hint = f.evaluate("""labels => {
        if (!document.body) return null;
        const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
        let n;
        while((n=walker.nextNode())) {
            const el=n.parentElement;
            if (!el || el.closest('.TiMu,script,style,template') || !el.getClientRects().length) continue;
            const text=n.textContent.trim();
            if(!text || text.length>180) continue;
            const hit=labels.find(l=>text.includes(l));
            if(hit) return hit;
        }
        return null;
    }""",BLOCKED)
    if hint in BLOCKED[:4]:
        return BLOCKED[0]
    return hint


def _doc_error(f):
    return f.evaluate('''labels => {
        const text = document.body?.innerText || '';
        if (text.length > 400) return null;
        return labels.find(t=>text.includes(t)) || null;
    }''', DOC_ERRORS)


def _viewer(frame):
    stack = [(frame, 0)]
    candidates = []
    errors = []
    while stack:
        f, depth = stack.pop()
        if depth > 5 or f.is_detached():
            continue
        try:
            name = ''
            if depth:
                owner = f.frame_element()
                name = owner.get_attribute('id') or ''
                # 这两张是 AI 脑图/词云面板，绝不能用它们证明读完了正文。
                if name.startswith('document_content_') or not owner.is_visible():
                    continue
            stack.extend((child, depth + 1) for child in f.child_frames)
            error = _doc_error(f)
            if error:
                errors.append(error)
                continue
            screen = '/screen/' in urlsplit(f.url).path or name in ('panView', 'wpsView')
            ready = f.evaluate('''screen => {
                const large = [...document.images].some(e=>e.complete && e.naturalWidth>160 && e.naturalHeight>120);
                const body = [...document.querySelectorAll('canvas,.page,.slide,article,[data-page-number],.pdfViewer')]
                    .some(e=>e.clientWidth > 80 && e.clientHeight > 80);
                return body || (large && (screen || !document.querySelector('iframe')));
            }''', screen)
            if ready:
                candidates.append((int(screen), depth, f))
        except Error:
            continue
    if candidates:
        return max(candidates, key=lambda item:item[:2])[2], None
    return None, errors[0] if errors else None


def document_viewer(page, frame, deadline, wait=18):
    """等待正文，不把空白 iframe 当作就绪；只切换一次平台提供的备用预览。"""
    reason = None
    expanded = False
    switched = False
    for attempt in range(2):
        stop = min(deadline, time.time()+wait)
        while time.time() < stop:
            viewer, reason = _viewer(frame)
            if viewer:
                return viewer, None
            if reason and reason not in ('文档转换中', '正在转换'):
                break
            if not expanded and not reason and frame.locator('.modularName:visible').count():
                expand = frame.get_by_text(re.compile(r'^\s*(展开|展开文档|Expand)\s*$')).first
                if expand.is_visible():
                    expanded = True
                    try:
                        expand.click(timeout=2500)
                        print('  已展开折叠文档',flush=True)
                    except Error:
                        print('  课件展开失败',flush=True)
            page.wait_for_timeout(450)
        if attempt or time.time() >= deadline or reason in ('无权限查看','文件已删除','资源已删除','文件不存在'):
            break
        switch = frame.locator('#otherOpen:visible, #otherOpen1:visible, .OtherOpen:visible, .otherOpen:visible').first
        if not switch.count():
            break
        try:
            switch.click(timeout=3000)
            switched = True
            print('  默认预览不可用，切换页面的其他预览方式', flush=True)
        except Error:
            break
    if not reason and not frame.is_detached():
        print(f'  课件诊断：展开={expanded} 备用预览={switched} 子框架={len(frame.child_frames)}',flush=True)
        if switched:
            reason = '两种文档预览均未加载'
        elif not frame.child_frames:
            reason = '未生成文档预览框架'
    return None, reason or '文档正文未加载'
