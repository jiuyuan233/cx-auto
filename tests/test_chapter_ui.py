"""模拟 #204 早班故障。只用本地 DOM 和拦截请求，不加载平台内容。"""
from collections import Counter
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch, Mock
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import chapter_ui as ui
import cx_watcher as w
import quiz_ui as quiz


class ChapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw=sync_playwright().start()
        cls.browser=cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        self.page=self.browser.new_page()
        self.addCleanup(self.page.close)
        self.page.route('**/*',lambda r:r.fulfill(body='<body></body>',content_type='text/html'))
        self.page.goto('https://test.invalid/mooc-ans/knowledge/cards')

    def work(self, html):
        self.page.set_content('<div class=ans-attach-ct><i class=ans-job-icon></i><iframe src="https://test.invalid/ananas/modules/work/index.html"></iframe></div>')
        parent = self.page.frames[1]
        parent.set_content('<iframe src="https://test.invalid/mooc-ans/work/doHomeWorkNew?workId=3"></iframe>')
        frame = parent.child_frames[0]
        frame.set_content(html)
        return frame

    def test_empty_catalog_not_load_error(self):
        self.page.set_content('<iframe src="https://test.invalid/mooc2-ans/mycourse/studentcourse"></iframe>')
        frame=self.page.frames[1]
        for label in ('暂无章节内容','暂无章节','暂无章节内容。'):
            frame.set_content(f'<p>{label}</p>')
            self.assertTrue(ui.empty_catalog(self.page))
        frame.set_content('<p style="display:none">暂无章节内容</p>')
        self.assertFalse(ui.empty_catalog(self.page))
        frame.set_content('<p>加载失败</p>')
        self.assertFalse(ui.empty_catalog(self.page))

    def test_hidden_copy_and_obstructed_row_center(self):
        self.page.set_content('''<div class=chapter_item id=cur77 hidden>副本</div>
           <div style="height:1200px"></div><div id=cur77 class=chapter_item onclick="window.hit=(window.hit||0)+1">
           <div class=catalog_name><span class=clicktitle>冷热源</span></div></div>
           <div style="height:1200px"></div><div style="position:fixed;left:40%;width:20%;height:100%;top:0"></div>''')
        self.assertTrue(ui.open_node(self.page,self.page.main_frame,'77'))
        self.assertEqual(self.page.evaluate('window.hit'),1)

    def test_teacher_blocked_only(self):
        self.work('<div>章节测验</div><div>教师未创建完成该测验</div>')
        stat={'issues':Counter(),'quizzes':0}
        with patch.object(w,'platform_allowed',return_value=True),patch.object(w,'ai_answer') as ai:
            self.assertTrue(w.process_node(self.page,stat,time.time()+10))
            ai.assert_not_called()
        self.assertEqual(stat['issues'],{'教师未创建完成该测验':1})
        self.assertEqual(stat['quizzes'],0)

    def test_deferred_expires_without_marking_complete(self):
        deferred={'1':100,'2':110,'3':120};pending=[{'kid':'1'},{'kid':'2'}]
        self.assertEqual(w.deferred_nodes(pending,deferred,100),{'2'})
        self.assertEqual(len(pending),2)
        self.assertEqual(w.deferred_nodes(pending,deferred,110),set())

    def test_alternate_viewer_and_ignore_auxiliary_panel(self):
        self.page.set_content('''<iframe id=document_content_1 srcdoc="<canvas height=300></canvas>"></iframe>
            <button id=otherOpen onclick="document.querySelector('#wpsView').hidden=false"><span class=otherOpenIcon>其他方式打开</span></button>
            <iframe id=wpsView hidden srcdoc="<canvas height=600></canvas>"></iframe>''')
        frame, reason=ui.document_viewer(self.page,self.page.main_frame,time.time()+4,wait=0.3)
        self.assertIsNone(reason)
        self.assertEqual(frame.frame_element().get_attribute('id'),'wpsView')

    def test_deleted_document_not_counted(self):
        self.page.set_content('<div>文件已删除</div><div id=otherOpen><span class=otherOpenIcon onclick="window.bad=true">其他方式打开</span></div>')
        self.assertEqual(ui.document_viewer(self.page,self.page.main_frame,time.time()+2),(None,'文件已删除'))
        self.assertFalse(self.page.evaluate('window.bad'))

    def test_receipt_on_original_card_only(self):
        frame=self.work('''<button onclick="top.postMessage('finish','*')">提交</button>''')
        self.page.evaluate('''()=>window.onmessage=()=>document.querySelector('.ans-attach-ct').classList.add('ans-job-finished')''')
        self.assertTrue(quiz.submit_quiz(self.page,frame,timeout=2))

    def test_other_card_not_receipt(self):
        frame=self.work('''<button onclick="window.count=(window.count||0)+1">提交</button>''')
        self.page.evaluate('''()=>document.body.insertAdjacentHTML('beforeend','<div class="ans-attach-ct ans-job-finished">已完成</div>')''')
        self.assertFalse(quiz.submit_quiz(self.page,frame,timeout=0.6))
        self.assertEqual(frame.evaluate('window.count'),1)

    def test_platform_error_never_reclick(self):
        frame=self.work('''<button onclick="window.n=(window.n||0)+1;document.querySelector('.toast').hidden=false">提交</button><div hidden class=toast>请刷新页面后重试</div>''')
        self.assertFalse(quiz.submit_quiz(self.page,frame,timeout=2))
        self.assertEqual(frame.evaluate('window.n'),1)

    def test_quota_cooldown_on_first_failure(self):
        with patch.dict(w.AI_FAIL_BREAKS,{},clear=True),patch.object(w,'ai_endpoints',return_value=[('mock','','model')]),patch.object(w.requests,'post',return_value=Mock(status_code=429,headers={'Retry-After':'900'})) as post:
            now=time.time()
            self.assertIsNone(w.ai_answer('mock rate test',[]))
            self.assertIsNone(w.ai_answer('second rate test',[]))
            self.assertEqual(post.call_count,1)
            self.assertGreaterEqual(w.AI_FAIL_BREAKS['mock|model'][1],now+900)

    def test_teacher_and_other_task_not_deferred(self):
        self.work('<p>教师未创建完成该测验</p>')
        cards={'pdf':[], 'reading':[], 'video':[Mock()]}
        stat={'issues':Counter(),'quizzes':0,'videos':0}
        with patch.object(w,'platform_allowed',return_value=True),patch.object(w,'media_cards',return_value=cards),patch.object(w,'play_media',return_value=True):
            self.assertFalse(w.process_node(self.page,stat,time.time()+10))
        self.assertEqual(stat['videos'],1)

    def test_wrong_result_id_rejected(self):
        frame=self.work('<div>已完成</div>')
        self.assertFalse(quiz._matching_result(frame,('1','2','111')))
        self.assertTrue(quiz._matching_result(frame,('1','2','3')))

    def test_blocked_override_without_reading_question_text(self):
        f=self.work('<div class=TiMu>选项：已截止</div><button>提交</button>')
        self.assertTrue(quiz.chapter_quiz(f))
        f.set_content('<div>教师尚未发布</div><div class=TiMu>题目</div><button>提交</button>')
        self.assertFalse(quiz.chapter_quiz(f))
        self.assertEqual(ui.work_blocker(f),'教师未创建完成该测验')

    def test_collapsed_document(self):
        self.page.set_content('<span class=modularName>文档</span><button onclick="document.querySelector(`canvas`).hidden=false">展开</button><canvas hidden></canvas>')
        viewer,reason=ui.document_viewer(self.page,self.page.main_frame,time.time()+4,wait=2)
        self.assertIsNotNone(viewer)
        self.assertIsNone(reason)

    def test_delayed_judgement_saved(self):
        self.page.set_content("""<input id=answer3 type=hidden><ul><li qid=3 onclick="window.n=(window.n||0)+1;setTimeout(()=>{this.classList.add('selected');answer3.value='true'},480)"><span class=num_option data=true>对</span></li><li qid=3><span class=num_option data=false>错</span></li></ul>""")
        self.assertTrue(quiz.select_options(self.page,self.page.locator('li').all(),[0],False))
        self.assertEqual(self.page.evaluate('window.n'),1)

    def test_structured_content_without_reasoning(self):
        self.assertEqual(w.final_text([{'type':'reasoning','text':'A'},{'type':'text','text':'B'}]),'B')
        self.assertEqual(w.final_text('<think>A</think> C'),'C')
        self.assertEqual(w.final_text('<think>A'),'')
        self.assertEqual(w.final_text(None),'')
