import base64
import io
import sys
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import course_cards as cc
import cx_watcher as w
import update_readme


class CardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(args=['--autoplay-policy=no-user-gesture-required'])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.page.route('**/*', lambda r: r.fulfill(body='<body></body>', content_type='text/html'))

    def test_multiple_pages(self):
        self.page.goto('https://test.invalid/mooc-ans/knowledge/cards')
        self.page.set_content('''<ul class=prev_ul><li id=dct1 class=active>1</li>
            <li id=dct2 onclick="dct1.className='';this.className='active'">2</li></ul>''')
        with patch.object(self.page, 'wait_for_timeout'):
            self.assertEqual(list(cc.card_pages(self.page, time.time()+10)), [(1,2),(2,2)])
        self.assertEqual(self.page.locator('.active').inner_text(), '2')

    def test_skip_finished_and_optional(self):
        self.page.goto('https://test.invalid/mooc-ans/knowledge/cards')
        self.page.set_content(''.join(f'<div class="ans-attach-ct {cls}">{icon}<iframe src="https://test.invalid/ananas/modules/{kind}/index.html"></iframe></div>' for cls,icon,kind in (
            ('ans-job-finished','<i class=ans-job-icon></i>','video'), ('','','video'),
            ('','<i class=ans-job-icon></i>','audio'), ('','<i class=ans-job-icon></i>','pdf'))))
        self.assertEqual({k:len(v) for k,v in cc.media_cards(self.page).items()}, {'video':0,'audio':0,'pdf':1,'reading':0})

    def test_real_audio_end(self):
        buf = io.BytesIO()
        with wave.open(buf,'wb') as data:
            data.setparams((1,2,8000,0,'NONE','NONE'))
            data.writeframes(bytes(4000))
        uri = 'data:audio/wav;base64,' + base64.b64encode(buf.getvalue()).decode()
        self.page.set_content(f'<audio></audio><audio class=vjs-tech src="{uri}"></audio>')
        self.assertIs(cc.play_media(self.page,self.page.main_frame,'audio',time.time()+12), True)
        self.assertTrue(self.page.locator('.vjs-tech').evaluate('el=>el.ended'))

    def test_pdf_scrolls_inner_frame_beyond_20_screens(self):
        self.page.set_content('<iframe src="https://test.invalid/ananas/modules/pdf/index.html"></iframe>')
        outer = self.page.frames[1]
        outer.set_content('<iframe height=120 src="https://test.invalid/screen/test"></iframe>')
        viewer = outer.child_frames[0]
        viewer.set_content('<canvas height=3400></canvas>')
        with patch.object(self.page, 'wait_for_timeout'):
            self.assertIs(w.read_courseware(self.page, outer, time.time()+10), True)
        self.assertGreater(viewer.evaluate('scrollY'), 3200)

    def test_exam_excluded(self):
        self.page.set_content('<iframe src="https://test.invalid/exam-ans/work/doHomeWorkNew"></iframe>')
        self.page.frames[1].set_content('<div class=TiMu>test</div><button>提交</button>')
        self.assertEqual(w.find_works(self.page.frames), {})

    def test_cursor(self):
        nodes=[{'kid':i} for i in 'abcde']
        self.assertEqual([n['kid'] for n in w.rotate_nodes(nodes,'b',{'d','a'})],list('ceb'))
        self.assertEqual(w.rotate_nodes(nodes,'x',set('abcde')),[])

    def test_snapshot(self):
        row=dict(course='test',videos=0,quizzes=1,audios=2,left=1,done_pt=2,total_pt=3,issues={'需复查':1})
        text=update_readme.render(dict(updated_at='today',videos=0,quizzes=1,audios=2,courses=[row]))
        self.assertIn('音频 +2', text)
        self.assertIn('需复查 1', text)
        self.assertIn('2/3',text)

    def test_reading_and_unknown_tasks(self):
        from collections import Counter
        self.page.goto('https://test.invalid/mooc-ans/knowledge/cards')
        self.page.set_content(''.join(f'<div class="ans-attach-ct"><i class=ans-job-icon></i><iframe src="https://test.invalid/ananas/modules/{kind}/index.html"></iframe></div>' for kind in ['article','ebook','ppt','insertbbs','survey','custom']))
        issues=Counter()
        cards=cc.media_cards(self.page,issues)
        self.assertEqual(len(cards['reading']),2)
        self.assertEqual(len(cards['pdf']),1)
        self.assertFalse(issues)
        frame=cards['reading'][0]
        frame.set_content('<article style="height:900px">'+('正文'*50)+'</article>')
        with patch.object(self.page,'wait_for_timeout'):
            self.assertTrue(w.read_article(self.page,frame,time.time()+10))
        self.assertGreater(frame.evaluate('scrollY'), 600)

    def test_flexible_chapter_markup(self):
        self.page.set_content('<div title="甲" id="cur1" class="chapter_item active"></div><div id="cur2" class="chapter_item"><i class="icon_yiwanc"></i></div>')
        self.assertEqual(w.unfinished_nodes(self.page.main_frame),[{'kid':'1','title':'甲'}])

    def test_outside_chapter_ignored(self):
        self.page.goto('https://test.invalid/mooc2/work/list')
        self.page.set_content('<div class="ans-attach-ct"><i class=ans-job-icon></i><iframe src="https://test.invalid/ananas/modules/video/index.html"></iframe></div>')
        self.assertFalse(any(cc.media_cards(self.page).values()))
        self.assertFalse(hasattr(w,'check_assignments'))

    def test_zero_task_chapter_is_pending_until_checked(self):
        self.page.set_content('<div id=cur1114285171 class=chapter_item title="已完成"><i class=icon_yiwanc></i></div>'
                              '<div id=cur1114285172 class=chapter_item title="仅访问"><div class=catalog_task>0</div></div>')
        pending=w.unfinished_nodes(self.page.main_frame)
        self.assertEqual(pending,[{'kid':'1114285172','title':'仅访问','visit_only':True}])
        waiting={'1114285172':time.time()+86400}
        self.assertEqual(w.deferred_nodes(pending,waiting,time.time()), set())
        self.assertFalse(waiting)

    def test_text_only_pages_added_after_initial_scan(self):
        self.page.goto('https://test.invalid/mooc-ans/knowledge/cards')
        self.page.set_content('<ul class=prev_ul><li id=dct1 class=active>1</li></ul>')
        with patch.object(self.page,'wait_for_timeout'):
            it=cc.card_pages(self.page,time.time()+10)
            self.assertEqual(next(it),(1,1))
            self.page.evaluate("""()=>{const li=document.createElement('li');li.id='dct2';li.textContent='2';
                li.onclick=()=>{dct1.className='';li.className='active'};document.querySelector('ul').append(li)}""")
            self.assertEqual(list(it),[(2,2)])

    def test_two_blank_pages_processed_no_ai(self):
        from collections import Counter
        self.page.goto('https://test.invalid/mycourse/studentstudy')
        self.page.set_content('<ul class=prev_ul><li class=active id=dct1>1</li><li id=dct2 onclick="dct1.className=\'\';this.className=\'active\';window.hit=(window.hit||0)+1">2</li></ul><iframe src="https://test.invalid/mooc-ans/knowledge/cards"></iframe>')
        stat={'issues':Counter(),'quizzes':0,'materials':0,'videos':0}
        with patch.object(self.page,'wait_for_timeout'), patch.object(w,'platform_allowed',return_value=True),patch.object(w,'ai_answer') as ai:
            self.assertFalse(w.process_node(self.page,stat,time.time()+10))
            ai.assert_not_called()
        self.assertEqual(self.page.evaluate('window.hit'),1)
        self.assertEqual(stat['quizzes']+stat['videos']+stat['materials'],0)

    def test_no_card_iframe_still_opens_tab_two(self):
        self.page.goto('https://test.invalid/mycourse/studentstudy?chapterId=123')
        self.page.set_content("""<ul class=prev_ul><li id=dct1 class=active>1</li>
            <li id=dct2 onclick="dct1.className='';this.className='active'">2</li></ul>""")
        with patch.object(self.page,'wait_for_timeout'):
            self.assertEqual(list(cc.card_pages(self.page,time.time()+10)),[(1,2),(2,2)])
        self.assertEqual(self.page.locator('li.active').inner_text(),'2')

    def test_broken_page_does_not_stop_later_tabs(self):
        self.page.goto('https://test.invalid/mycourse/studentstudy')
        self.page.set_content("""<ul class=prev_ul><li id=dct1 class=active>1</li><li id=dct2 hidden>2</li>
            <li id=dct3 onclick="dct1.className='';this.className='active'">3</li></ul>""")
        with patch.object(self.page,'wait_for_timeout'):
            self.assertEqual(list(cc.card_pages(self.page,time.time()+10)),[(1,3),(3,3)])

    def test_cross_origin_navigation_after_chapter_click(self):
        def mock(route):
            url=route.request.url
            if 'studentcourse' in url:
                body="""<div id=cur123 class=chapter_item onclick="top.location='https://other.invalid/mycourse/studentstudy?chapterId=123'"><div class=catalog_name><span class=clicktitle>章节</span></div></div>"""
            elif 'studentstudy' in url:
                body='<iframe src="https://other.invalid/knowledge/cards?knowledgeId=123"></iframe>'
            elif '/stu' in url:
                body='<iframe src="https://first.invalid/mycourse/studentcourse"></iframe>'
            else:
                body='<body>mock</body>'
            route.fulfill(body=body,content_type='text/html')
        self.page.route('**/*',mock)
        for _ in range(8):
            self.page.goto('https://first.invalid/stu')
            self.assertTrue(w.open_node(self.page,self.page.frames[1],'123'))
            self.assertTrue(cc.wait_for_chapter(self.page,'123',time.time()+4))
            self.assertEqual(cc.page_ids(self.page),[])

    def test_wrong_chapter_not_ready(self):
        self.page.goto('https://test.invalid/mycourse/studentstudy?chapterId=122')
        self.assertFalse(cc.wait_for_chapter(self.page,'123',time.time()+0.1))

    def test_all_chapter_errors_fail_job_but_not_empty_catalog(self):
        with self.assertRaisesRegex(RuntimeError,'全部失败'):
            w.check_node_results([dict(node_attempts=117,node_failures=117),{}])
        w.check_node_results([dict(node_attempts=0,node_failures=0)])
        w.check_node_results([dict(node_attempts=3,node_failures=1)])

    def test_diagnostics_no_url_or_secret(self):
        msg=w.safe_error(RuntimeError('https://test.invalid/?enc=private'))
        self.assertNotIn('private', msg)
        self.assertTrue(cc.navigation_changed(Exception('Execution context was destroyed')))
        self.assertFalse(cc.navigation_changed(Exception('unexpected selector')))

    def test_single_hidden_active_waits_for_slow_cards(self):
        self.page.goto('https://test.invalid/mycourse/studentstudy')
        self.page.set_content('<ul class=prev_ul hidden><li id=dct1 class=active onclick="window.clicked=true">1</li></ul>')
        with patch.object(cc,'_ready_page',side_effect=[False,False,True,True]),patch.object(self.page,'wait_for_timeout'):
            self.assertEqual(list(cc.card_pages(self.page,time.time()+5)),[(1,1)])
        self.assertFalse(self.page.evaluate('window.clicked'))

    def test_pending_audio_reported_only(self):
        from collections import Counter
        self.page.goto('https://test.invalid/mooc-ans/knowledge/cards')
        self.page.set_content('<div class=ans-attach-ct><i class=ans-job-icon></i><iframe src="https://test.invalid/ananas/modules/audio/index.html"></iframe></div>')
        issues=Counter()
        self.assertFalse(any(cc.media_cards(self.page,issues).values()))
        self.assertEqual(issues['独立音频（范围外，未播放）'],1)
