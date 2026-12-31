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
        self.page.set_content('''<ul class=prev_ul><li id=dct1 class=active>1</li>
            <li id=dct2 onclick="dct1.className='';this.className='active'">2</li></ul>''')
        with patch.object(self.page, 'wait_for_timeout'):
            self.assertEqual(list(cc.card_pages(self.page, time.time()+10)), [(1,2),(2,2)])
        self.assertEqual(self.page.locator('.active').inner_text(), '2')

    def test_skip_finished_and_optional(self):
        self.page.set_content(''.join(f'<div class="ans-attach-ct {cls}">{icon}<iframe src="https://test.invalid/ananas/modules/{kind}/index.html"></iframe></div>' for cls,icon,kind in (
            ('ans-job-finished','<i class=ans-job-icon></i>','video'), ('','','video'),
            ('','<i class=ans-job-icon></i>','audio'), ('','<i class=ans-job-icon></i>','pdf'))))
        self.assertEqual({k:len(v) for k,v in cc.media_cards(self.page).items()}, {'video':0,'audio':1,'pdf':1,'reading':0})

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
        self.page.set_content(''.join(f'<div class="ans-attach-ct"><i class=ans-job-icon></i><iframe src="https://test.invalid/ananas/modules/{kind}/index.html"></iframe></div>' for kind in ['article','ebook','ppt','insertbbs','survey','custom']))
        issues=Counter()
        cards=cc.media_cards(self.page,issues)
        self.assertEqual(len(cards['reading']),2)
        self.assertEqual(len(cards['pdf']),1)
        self.assertEqual(sum(issues.values()),3)
        frame=cards['reading'][0]
        frame.set_content('<article style="height:900px">'+('正文'*50)+'</article>')
        with patch.object(self.page,'wait_for_timeout'):
            self.assertTrue(w.read_article(self.page,frame,time.time()+10))
        self.assertGreater(frame.evaluate('scrollY'), 600)

    def test_flexible_chapter_markup(self):
        self.page.set_content('<div title="甲" id="cur1" class="chapter_item active"></div><div id="cur2" class="chapter_item"><i class="icon_yiwanc"></i></div>')
        self.assertEqual(w.unfinished_nodes(self.page.main_frame),[{'kid':'1','title':'甲'}])

    def test_independent_assignment_rows(self):
        from collections import Counter
        self.page.set_content('<button>作业</button><iframe src="https://test.invalid/mooc2/work/list"></iframe>')
        f=self.page.frames[1]
        f.set_content('<div>未完成</div>'+''.join(f'<li onclick="goTask()"><p class=overHidden2>{title}</p><p class=status>{state}</p>{timer}</li>' for title,state,timer in [('口语测试','未交',''),('甲','未交',''),('乙','待批阅',''),('丙','未提交','<div class="time notOver"></div>')]))
        issues=Counter()
        w.check_assignments(self.page,issues)
        self.assertEqual(sum(issues.values()),3)
        self.assertEqual(issues['独立作业需本人参与'],1)
        self.assertEqual(issues['限时独立作业待处理'],1)
