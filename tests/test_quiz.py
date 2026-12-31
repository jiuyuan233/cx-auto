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
        self.page.goto('https://test.invalid/mooc-ans/knowledge/cards')
        self.frame = self.make_works(['doHomeWorkNew'])[0]
        ai = patch.object(watcher, 'ai_answer', return_value='B')
        self.answer = ai.start()
        self.addCleanup(ai.stop)

    def make_works(self, paths):
        self.page.set_content(''.join('<div class="ans-attach-ct"><i class="ans-job-icon"></i>'
            '<iframe src="https://test.invalid/ananas/modules/work/index.html"></iframe></div>' for _ in paths))
        frames = []
        for wrapper,path in zip(self.page.main_frame.child_frames,paths):
            wrapper.set_content(f'<iframe src="https://test.invalid/mooc-ans/work/{path}"></iframe>')
            frames.append(wrapper.child_frames[0])
        return frames

    def test_standalone_and_personal_never_touched(self):
        self.assertFalse(self.solve('<h1>口语测试</h1>'+CHOICE+BUTTON))
        self.assertFalse(self.frame.evaluate('window.n'))
        self.page.set_content('<iframe src="https://test.invalid/mooc-ans/work/doHomeWorkNew"></iframe>')
        standalone=self.page.frames[1]
        standalone.set_content(CHOICE+BUTTON)
        self.assertFalse(watcher.solve_quiz(self.page, standalone))
        self.assertFalse(ui.submit_quiz(self.page, standalone))
        self.assertFalse(standalone.evaluate('window.n'))
        self.answer.assert_not_called()

    def test_non_task_and_finished_work(self):
        self.frame.set_content(CHOICE+BUTTON)
        self.page.locator('.ans-attach-ct').evaluate("el=>el.classList.add('ans-job-finished')")
        self.assertFalse(ui.find_works(self.page.frames))
        self.page.locator('.ans-attach-ct').evaluate("el=>{el.classList.remove('ans-job-finished');el.querySelector('i').remove()}")
        self.assertFalse(ui.find_works(self.page.frames))
        self.answer.assert_not_called()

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
            setInterval(()=>{if (window.done) window.frames[0].frames[0].postMessage('ok','*')},100)}''')
        self.assertTrue(self.solve(CHOICE + '''<button onclick="top.postMessage('ask','*')">提交作业</button>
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
        first, last = self.make_works(['doHomeWorkNew','selectWorkQuestionYiPiYue'])
        first.set_content(CHOICE + BUTTON)
        last.set_content(CHOICE + '<div>已完成</div>')
        self.assertEqual(list(watcher.scan_task_frames(self.page)[1].values()), [first])
        self.assertFalse(ui.submit_quiz(self.page, last, timeout=0.5))
        self.assertFalse(first.evaluate('window.n'))


    def test_multiple_works_skip_review_and_duplicate(self):
        works=self.make_works(['doHomeWorkNew?workId=1', 'selectWorkQuestionYiPiYue',
                               'doHomeWorkNew?workId=2', 'doHomeWorkNew?workId=2&enc=other'])
        for frame in works:
            frame.set_content(CHOICE + BUTTON)
        self.answer.side_effect = [None, 'B']
        self.assertEqual(watcher.solve_node_quizzes(self.page, float('inf')), (1, 2))
        self.assertEqual(self.answer.call_count, 2)
        self.assertEqual([f.evaluate('window.n || 0') for f in works], [0, 0, 1, 0])

    def test_seven_collapsed_ueditors(self):
        self.answer.return_value = 'a|b|c|d|e|f|g'
        card = '''<div class=blankItemDiv><div class=InpDIV>展开</div><div class=textDIV hidden>
            <iframe id=ueditor_1 srcdoc="<body class=view contenteditable=true></body>"></iframe>
            <textarea hidden></textarea></div></div>'''
        html = '''<div class=TiMu><div class=Zy_TItle>【填空题】seven</div>
            <input name=tiankongsize1 type=hidden value=7><input id=answertype1 type=hidden value=2>'''
        html += card * 7 + '''</div><script>document.addEventListener('click', e=>{
            if(!e.target.matches('.InpDIV'))return;
            document.querySelectorAll('.InpDIV').forEach(b=>{b.hidden=false;b.nextElementSibling.hidden=true});
            e.target.hidden=true;e.target.nextElementSibling.hidden=false})</script>
            <button onclick="this.innerText='已提交'">提交</button>'''
        self.assertTrue(self.solve(html))
        self.assertEqual([f.locator('body').text_content() for f in self.frame.child_frames], list('abcdefg'))
        self.assertEqual(self.answer.call_args.kwargs['blanks'], 7)

    def test_reading_five_children(self):
        html = '''<div class=TiMu><div class="Zy_TItle clearfix">一段短文</div>
            <input id=answertype1 type=hidden value=15>'''
        for i in range(5):
            html += f'''<div class=readCompreHensionItem><input type=hidden name=readCompreHension-childType value=0>
                <div class=clear>第{i+1}小题</div><input id=answer{i} type=hidden><ul>'''
            for letter in 'ABCD':
                html += f'''<li qid="{i}" onclick="this.firstChild.classList.add('check_answer');
                    document.getElementById('answer{i}').value='{letter}'"><span class=num_option data="{letter}"></span>
                    <a class=after>选项{letter}</a></li>'''
            html += '</ul></div>'
        self.assertTrue(self.solve(html + '</div>' + BUTTON))
        self.assertEqual(self.answer.call_count, 5)
        for i, call in enumerate(self.answer.call_args_list):
            self.assertIn('一段短文', call.args[0])
            self.assertIn(f'第{i+1}小题', call.args[0])
            self.assertEqual(len(call.args[1]), 4)

    def test_missing_saved_answer_blocks_submit(self):
        html = '''<div class=TiMu><div class=Zy_TItle>【单选题】选择</div><input id=answer1 type=hidden><ul>
            <li qid=1><span class=num_option data=A></span>甲</li>
            <li qid=1 onclick="this.firstChild.classList.add('check_answer')"><span class=num_option data=B></span>乙</li>
            </ul></div>'''
        self.assertFalse(self.solve(html + BUTTON))
        self.assertFalse(self.frame.evaluate('window.n'))

    def test_school_popup_does_not_submit_incomplete_quiz(self):
        html = '''<button onclick="document.querySelector('#workpop').hidden=false">提交</button>
            <div id=workpop hidden><div class=popDiv><div id=popcontent>您还有未做完的题，确认提交吗？</div>
            <a id=popno class=btnBlue onclick="window.cancelled=true">取消</a>
            <a id=popok onclick="window.clicked=true">提交</a></div></div>'''
        self.assertFalse(self.solve(CHOICE + html))
        self.assertFalse(self.frame.evaluate('window.clicked'))
        self.assertTrue(self.frame.evaluate('window.cancelled'))
        self.frame.evaluate('window.cancelled=false')
        self.frame.set_content(html.replace('您还有未做完的题，确认提交吗？', '确认提交？').replace('window.clicked=true', "this.innerText='已完成'"))
        self.assertTrue(ui.submit_quiz(self.page, self.frame, timeout=2))
        self.assertFalse(self.frame.evaluate('window.cancelled'))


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
