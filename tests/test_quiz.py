"""离线 Chromium 回归：不访问课程平台、不发模型请求。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import cx_watcher as watcher
import quiz_ui as ui


CHOICE = '''<div class="TiMu"><div class="Zy_TItle"><div class="clearfix">【单选题】选第二项</div></div>
<ul><li></li><li onclick="this.querySelector('input').checked=true"><input type=radio name=q>
<label><span class=after>A. 第一项</span></label></li>
<li onclick="this.querySelector('input').checked=true"><input type=radio name=q>
<label><span class=after>B. 第二项</span></label></li></ul></div>'''
BLANK = '''<div class=TiMu><div class=firstUlList>【填空题】填两空</div>
<textarea hidden></textarea><input type=text><iframe srcdoc="<body contenteditable=true></body>"></iframe></div>'''
BUTTON = '''<a class=btnSubmit onclick="window.n=(window.n||0)+1;document.querySelector('.popDiv').hidden=false">提交</a>
<div class=popDiv hidden><div class=popBottom><a onclick="window.cancelled=true">取消</a>
<a class=btnBlue onclick="document.body.innerHTML='<div>已完成</div>'">提交</a></div></div>'''


class BrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.page.route('**/*', lambda r: r.fulfill(body='<body></body>', content_type='text/html'))
        self.page.set_content('<iframe src="https://test.invalid/work/doHomeWorkNew"></iframe>')
        self.frame = self.page.frames[1]
        ai = patch.object(watcher, 'ai_answer', return_value='B')
        self.answer = ai.start()
        self.addCleanup(ai.stop)

    def solve(self, html):
        self.frame.set_content(html)
        return watcher.solve_quiz(self.page, self.frame)

    def test_title_fallback_and_cancel_first(self):
        self.assertTrue(self.solve(CHOICE + BUTTON))
        self.answer.assert_called_once_with('【单选题】选第二项', ['第一项', '第二项'], kind='single')
        self.assertEqual(self.frame.evaluate('window.n'), 1)
        self.assertFalse(self.frame.evaluate('window.cancelled'))

    def test_multi_saved_selection(self):
        self.answer.return_value = 'A、C'
        html = '<div class=TiMu><div class=firstUlList>问题</div><input type=hidden name=answerType3 value=1><ul>'
        for text in ('甲', '乙', '丙'):
            html += f'''<li role=checkbox aria-checked="{'true' if text != '丙' else 'false'}"
                onclick="this.ariaChecked=String(this.ariaChecked!='true')">{text}</li>'''
        html += '''</ul></div><button onclick="this.innerText='提交成功'">交卷</button>'''
        self.assertTrue(self.solve(html))
        self.assertEqual(self.frame.locator('[aria-checked=true]').all_inner_texts(), ['甲', '丙'])

    def test_parent_confirmation_waits_for_receipt(self):
        self.page.evaluate('''() => {document.body.insertAdjacentHTML('beforeend',
            `<div role=dialog hidden>是否交卷？<button onclick="setTimeout(()=>window.done=true,300)">确定</button></div>`);
            window.addEventListener('message',()=>document.querySelector('[role=dialog]').hidden=false);
            setInterval(()=>{if (window.done) window.frames[0].postMessage('ok','*')},100)}''')
        self.assertTrue(self.solve(CHOICE + '''<button onclick="parent.postMessage('ask','*')">提交作业</button>
            <script>onmessage=()=>document.body.innerHTML='已交卷'</script>'''))

    def test_multi_blank_rich_text_and_plain_input(self):
        self.answer.return_value = 'first | <b>second</b>'
        self.assertTrue(self.solve(BLANK + '''<input type=button value=提交 onclick="this.insertAdjacentHTML('afterend','<div>已提交</div>')">'''))
        self.assertEqual(self.frame.locator('input[type=text]').input_value(), 'first')
        self.assertEqual(self.frame.child_frames[0].locator('body').inner_text(), '<b>second</b>')

    def test_incomplete_skips_submission(self):
        self.answer.side_effect = ['B', 'only one']
        self.assertFalse(self.solve(CHOICE + BLANK + BUTTON))
        self.assertFalse(self.frame.evaluate('window.n'))

    def test_no_answer_no_click(self):
        self.answer.return_value = None
        self.assertFalse(self.solve(CHOICE + BUTTON))
        self.assertFalse(self.frame.evaluate('window.n'))

    def test_enable_only_after_answer(self):
        html = CHOICE.replace('onclick="', 'onclick="setTimeout(()=>document.querySelector(\'button\').disabled=false,500);')
        self.assertTrue(self.solve(html + '<button disabled onclick="this.innerText=\'已提交\'">提交</button>'))

    def test_no_entry_does_not_call_ai(self):
        self.assertFalse(self.solve(CHOICE))
        self.answer.assert_not_called()

    def test_read_only_does_not_call_ai(self):
        self.assertFalse(self.solve(CHOICE + '<div>已完成</div>'))
        self.answer.assert_not_called()

    def test_missing_receipt_never_reclicks(self):
        self.frame.set_content(CHOICE + BUTTON.replace('已完成', '提交失败'))
        self.assertFalse(ui.submit_quiz(self.page, self.frame, timeout=0.8))
        self.assertEqual(self.frame.evaluate('window.n'), 1)

    def test_does_not_reclick_main_button_instead_of_dialog(self):
        self.frame.set_content(CHOICE + '''<button onclick="window.n=(window.n||0)+1">提交</button>''')
        self.assertFalse(ui.submit_quiz(self.page, self.frame, timeout=0.7))
        self.assertEqual(self.frame.evaluate('window.n'), 1)

    def test_prefers_editable_frame_not_last_result(self):
        self.page.set_content('<iframe src="https://test.invalid/work/a"></iframe><iframe src="https://test.invalid/work/view"></iframe>')
        first, last = self.page.frames[1:]
        first.set_content(CHOICE + BUTTON)
        last.set_content(CHOICE + '<div>已完成</div>')
        self.assertIs(watcher.scan_task_frames(self.page)[1], first)
        self.assertFalse(ui.submit_quiz(self.page, last, timeout=0.5))
        self.assertFalse(first.evaluate('window.n'))


class AnswerTest(unittest.TestCase):
    def test_personal_rate_limit(self):
        with patch.object(watcher, '_LAST_PERSONAL_REQUEST', 100), \
             patch.object(watcher.time, 'monotonic', return_value=102), \
             patch.object(watcher.time, 'sleep') as sleep:
            watcher._pace_personal('http://localhost')
            sleep.assert_not_called()
            watcher._pace_personal('https://integrate.api.nvidia.com/v1')
            sleep.assert_called_once_with(4.1)

    def test_match(self):
        for text, expected in [('答案：**B**', [1]), ('A、C', [0, 2]), ('AC', [0, 2]),
                               ('A,Z', []), ('Let me think', []), ('A or B', [])]:
            self.assertEqual(watcher.match_options(text, ['甲', '乙', '丙']), expected)

    def test_discard_bad_blank_cache(self):
        key = watcher._cache_key('q', [], 'blank')
        with patch.dict(watcher.AI_ANS_CACHE, {key: 'only one'}), \
             patch.object(watcher, 'ai_endpoints', return_value=[('mock', '', 'model')]), \
             patch.object(watcher.requests, 'post') as post:
            post.return_value.json.return_value = {'choices': [{'message': {'content': 'one|two'}}]}
            self.assertEqual(watcher.ai_answer('q', [], 'blank', blanks=2), 'one|two')
            self.assertEqual(watcher.AI_ANS_CACHE[key], 'one|two')

    def test_no_reasoning_cache(self):
        opts = ['甲', '乙']
        key = watcher._cache_key('q', opts, 'choice')
        with patch.dict(watcher.AI_ANS_CACHE, {key: 'Let me think'}), \
             patch.object(watcher, 'ai_endpoints', return_value=[('mock', '', 'model')]), \
             patch.object(watcher.requests, 'post') as post:
            post.return_value.json.return_value = {'choices': [{'message': {'content': '', 'reasoning': 'B'}}]}
            self.assertIsNone(watcher.ai_answer('q', opts))
            self.assertNotIn(key, watcher.AI_ANS_CACHE)


if __name__ == '__main__':
    unittest.main()
