import io
import os
import sys
import time
import unittest
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import cx_watcher as w
import expand_endpoints as ex
import model_policy as policy
import model_check


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.conf = dict(preferred=[],disabled=[],only=[],question_attempts=4,question_seconds=35,quiz_requests=24,quiz_seconds=120)
        self.routes=[('http://127.0.0.1:18900/v1','mock',str(i)) for i in range(30)]
        self.budget=policy.ModelBudget(self.conf)
        for ctx in (patch.object(w,'MODELS',self.budget),patch.object(w,'ai_endpoints',return_value=self.routes),
                    patch.dict(w.AI_ANS_CACHE,{},clear=True),patch.dict(w.AI_FAIL_BREAKS,{},clear=True)):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_choice_and_disable(self):
        self.conf.update(only=['dsh/2','dsh/4','dsh/1'],disabled=['dsh/4'])
        self.assertEqual(policy.rank(self.routes*2,self.conf,{}),[self.routes[2],self.routes[1]])
        self.conf.update(only=['dsh/unavailable'])
        self.assertEqual(policy.rank(self.routes,self.conf,{}),[])

    def test_cap_and_nim_fallback(self):
        self.routes.append((ex.NIM_BASE,'mock',ex.NIM_MODEL))
        with patch.object(w.requests,'post',return_value=Mock(status_code=503)) as post,patch.dict(w.AI_PERSONAL_USAGE),patch.object(w,'_pace_personal'):
            self.assertIsNone(w.ai_answer('bounded',['a','b']))
            self.assertEqual(post.call_count,4)
            self.assertEqual(post.call_args.kwargs['json']['model'],ex.NIM_MODEL)

    def test_quiz_budget(self):
        self.conf['quiz_requests']=2
        with self.budget.quiz(float('inf')),patch.object(w.requests,'post',return_value=Mock(status_code=502)) as post:
            w.ai_answer('broken',[])
            self.assertTrue(self.budget.exhausted())
            self.assertEqual(post.call_count,2)
        self.assertFalse(self.budget.exhausted())

    def test_gateway_down_preserves_direct(self):
        out=io.StringIO()
        with patch.dict(os.environ,{'NVIDIA_NIM_API_KEY':'mock'},clear=True),redirect_stdout(out):
            ex.main()
        self.assertIn(ex.OVH_BASE,out.getvalue())
        self.assertIn(ex.NIM_BASE,out.getvalue())
        self.assertNotIn('127.0.0.1',out.getvalue())

    def test_probe_status(self):
        with patch.object(model_check.requests,'post') as post:
            post.return_value.status_code=200
            for answer,expected in [('C','pass'),('D','incorrect'),('','empty'),('答案是C','format')]:
                post.return_value.json.return_value={'choices':[{'message':{'content':answer}}]}
                self.assertEqual(model_check.probe('mock','','m'),expected)

    def test_long_node_keeps_all_videos(self):
        p=Mock(frames=[])
        cards=dict(video=[Mock(),Mock(),Mock()],pdf=[],reading=[])
        stat=dict(issues=Counter(),videos=0,quizzes=0)
        with patch.object(w,'card_pages',return_value=[(1,1)]),patch.object(w,'media_cards',return_value=cards),patch.object(w,'platform_allowed',return_value=True),patch.object(w,'play_media',return_value=True) as play:
            self.assertFalse(w.process_node(p,stat,time.time()+30))
            self.assertEqual(play.call_count,3)
            self.assertEqual(stat['videos'],3)

    def test_failed_video_not_requeued(self):
        p=Mock();p.frames=[Mock(url='https://test.invalid/knowledge/cards')]
        with patch.object(w,'course_stu_url',return_value='mock'),patch.object(w,'goto_chapter_tree',return_value=Mock()),patch.object(w,'parse_progress',side_effect=[(4,10),(4,10)]),patch.object(w,'unfinished_nodes',return_value=[dict(kid='1',title='test')]),patch.object(w,'open_node',return_value=True),patch.object(w,'wait_for_chapter',return_value=True),patch.object(w,'process_node',return_value=False) as process:
            result=w.run_course(p,None,dict(name='test'),time.time()+30)
            self.assertFalse(result['more'])
            process.assert_called_once()
            self.assertEqual(result['left'],1)

    def test_first_choice_and_ovh_cooldown(self):
        pool=policy.ModelBudget(policy.settings())
        routes=[(ex.OVH_BASE,'','Qwen3.8-27B'),('http://127.0.0.1:18900/v1','','upstage/solar-mini-4-5-free'),('http://127.0.0.1:18900/v1','','kilo-auto/free')]
        with patch.object(policy.time,'monotonic',return_value=1):
            self.assertEqual(pool.candidates(routes[::-1],lambda e:False),routes)
            pool.start(routes[0])
            self.assertEqual(pool.candidates(routes,lambda e:False),routes[1:])
        with patch.object(policy.time,'monotonic',return_value=32):
            self.assertEqual(pool.candidates(routes,lambda e:False),routes)
