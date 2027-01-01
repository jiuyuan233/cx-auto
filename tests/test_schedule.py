"""调度回归，全程模拟时间和 HTTP，不接触学校服务器。"""
import os
import sys
import unittest
from collections import deque
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import scheduler as s
import cx_watcher as w
import check_courses
import run_shift
import preflight


def at(h, m):
    return datetime(2027, 1, 1, h, m, tzinfo=s.CST)


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        flags=patch.dict(os.environ,GITHUB_ACTIONS='true',CX_RUNNER_KIND='github-hosted',GITHUB_REPOSITORY='jiuyuan233/cx-auto',GITHUB_EVENT_NAME='workflow_dispatch',DISCOVERY_ONLY='false')
        flags.start()
        self.addCleanup(flags.stop)

    def test_local_always_denied(self):
        with patch.dict(os.environ,clear=True), patch.object(w.requests,'Session') as request, \
                patch.object(w,'sync_playwright') as browser, patch.object(w,'save_ledger') as write:
            for now in (at(1,48),at(8,15),at(13,0),at(20,59),at(21,0)):
                self.assertFalse(s.platform_allowed(now))
                self.assertIsNotNone(s.admission(now,{}))
                self.assertEqual(s.execution_cutoff(now),now.timestamp())
            with self.assertRaises(RuntimeError):
                w.build_session('mock','mock')
            w.main()
            request.assert_not_called()
            browser.assert_not_called()
            write.assert_not_called()

    def test_local_force_and_non_hosted_runner_rejected(self):
        for key,value in [('GITHUB_ACTIONS',''),('CX_RUNNER_KIND','self-hosted'),
                          ('GITHUB_REPOSITORY','other/repo'),('GITHUB_EVENT_NAME','push')]:
            with patch.dict(os.environ,{key:value,'FORCE':'true','MANUAL_ALL':'true','DISCOVERY_ONLY':'true'}):
                self.assertFalse(s.discovery_only())
                self.assertIsNotNone(s.admission(at(12,0),{}))

    def test_whole_day_all_modes(self):
        for event, force, discovery in [('workflow_dispatch','true','false'), ('schedule','false','true'),
                                         ('schedule','false','false'), ('workflow_dispatch','false','true')]:
            with patch.dict(os.environ, GITHUB_EVENT_NAME=event, FORCE=force, DISCOVERY_ONLY=discovery, MANUAL_ALL='true'):
                for minute in range(1440):
                    now = at(*divmod(minute,60)).astimezone(timezone.utc)
                    expected = 495 <= minute < 1260
                    self.assertEqual(s.admission(now, {}) is None, expected, (minute,event))
                    if expected:
                        self.assertLessEqual(s.execution_cutoff(now), at(21,0).timestamp())
                    else:
                        self.assertLessEqual(s.execution_cutoff(now), now.timestamp())

    def test_no_login_no_write_at_night(self):
        for h,m in [(1,48),(8,14),(21,0),(23,59)]:
            with patch.dict(os.environ, GITHUB_EVENT_NAME='workflow_dispatch',FORCE='true',MANUAL_ALL='true'), \
                 patch.object(w,'datetime') as clock, patch.object(w,'load_ledger',return_value={}), \
                 patch.object(w,'build_session') as login, patch.object(w,'save_ledger') as save, \
                 patch.object(w,'ensure_priority_file') as write:
                clock.now.return_value = at(h,m)
                w.main()
                login.assert_not_called()
                save.assert_not_called()
                write.assert_not_called()

    def test_precheck_after_delay(self):
        with patch.object(check_courses,'datetime') as clock, patch.object(w,'build_session') as login:
            clock.now.return_value=at(21,1)
            self.assertFalse(check_courses.proceed())
            login.assert_not_called()

    def test_supervisor_never_launches_at_night(self):
        with patch.object(run_shift,'datetime') as clock, patch.object(run_shift.subprocess,'Popen') as popen:
            clock.now.return_value=at(1,48)
            self.assertEqual(run_shift.supervise(),0)
            popen.assert_not_called()

    def test_hard_deadline(self):
        with patch.object(run_shift,'datetime') as clock, patch.object(run_shift.time,'time',return_value=at(20,58).timestamp()), \
             patch.object(run_shift,'load_ledger',return_value={}), patch.object(run_shift.subprocess,'Popen') as proc, \
             patch.object(run_shift,'POSIX',True), patch.object(run_shift.os,'killpg',create=True) as kill, \
             patch.object(run_shift.signal,'SIGKILL',9,create=True):
            clock.now.return_value=at(20,58)
            proc.return_value.wait.side_effect = [run_shift.subprocess.TimeoutExpired('mock',110),0]
            self.assertEqual(run_shift.supervise(),0)
            self.assertEqual(proc.return_value.wait.call_args_list[0].kwargs['timeout'],110)
            kill.assert_called_once_with(proc.return_value.pid,9)

    def test_interval_and_cooldown(self):
        ledger={'last_tick':at(8,37).isoformat(), 'last_try':{'11':at(8,37).isoformat()}}
        self.assertTrue(s.gate(at(14,21),ledger))
        self.assertIsNone(s.gate(at(14,22),ledger))
        self.assertIsNone(s.gate(at(8,40),ledger,True))
        courses=[dict(cid='1',clazz='1',name='课')]
        self.assertFalse(s.pick_courses(ledger,courses,at(9,21)))
        self.assertEqual(s.pick_courses(ledger,courses,at(9,22)),courses)

    def test_paginated_list_and_dedup(self):
        client = Mock()
        def html(i):
            return f'<a href="stucoursemiddle?courseid=1&amp;clazzid={i}&amp;cpi=2"><span class="course-name" title="课程{i}"></span></a>'
        client.get.side_effect = [Mock(text=''.join(html(i) for i in range(100))),Mock(text=html(99)+html(100))]
        with patch.object(w,'datetime') as clock:
            clock.now.return_value=at(9,0)
            courses=w.list_courses(client)
        self.assertEqual(len(courses),101)
        self.assertEqual(courses[-1]['name'],'课程100')
        self.assertEqual(client.get.call_args.kwargs['params']['start'],'100')

    def test_new_class_first_and_zero_paused(self):
        old=dict(cid='1',clazz='1',name='同名')
        fresh=dict(cid='1',clazz='2',name='同名')
        disabled=dict(cid='2',clazz='3',name='暂停')
        ledger={'progress':{'11':{}}}
        self.assertEqual(s.pick_courses(ledger,[old,fresh,disabled],at(8,15),{'同名':50,'暂停':0}),[fresh,old])
        courses=[old];queue=deque(courses)
        with patch.object(w,'ensure_priority_file'),patch.object(w,'load_priority',return_value={'同名':50,'暂停':0}):
            self.assertTrue(w.enqueue_new(courses,[fresh,disabled,fresh],queue,ledger))
            self.assertFalse(w.enqueue_new(courses,[fresh],queue,ledger))
        self.assertEqual(list(queue),[fresh,old])

    def test_discovery_no_old_work_or_tick(self):
        ledger={'progress':{'11':{}},'last_tick':at(8,37).isoformat()}
        with patch.dict(os.environ, GITHUB_EVENT_NAME='schedule',DISCOVERY_ONLY='true',CX_PHONE='fake',CX_PASSWORD='fake'), \
             patch.object(w,'datetime') as clock, patch.object(w,'load_ledger',return_value=ledger), \
             patch.object(w,'build_session'),patch.object(w,'list_courses',return_value=[dict(cid='1',clazz='1',name='旧课')]), \
             patch.object(w,'save_ledger') as save,patch.object(w,'sync_playwright') as launch, \
             patch.object(w.time,'time',return_value=at(9,15).timestamp()),patch.object(w,'SHIFT_END',float('inf')):
            clock.now.return_value=at(9,15)
            w.main()
            self.assertEqual(ledger['last_tick'],at(8,37).isoformat())
            save.assert_not_called()
            launch.assert_not_called()

    def test_workflow_guard(self):
        workflow=(Path(__file__).resolve().parents[1]/'.github/workflows/cx-watch.yml').read_text('utf8')
        self.assertNotIn('manual_all',workflow.lower())
        self.assertIn("if: needs.preflight.outputs.allowed == 'true'",workflow)
        self.assertIn('python scripts/run_shift.py',workflow)
        self.assertIn("steps.tick.outputs.started == 'true'",workflow)

    def test_night_rejected_before_querying_other_runs(self):
        check=Mock()
        for h,m in [(0,0),(3,30),(8,14),(21,0),(23,59)]:
            with patch.dict(os.environ,FORCE='true'):
                self.assertIn('夜间',preflight.decide(at(h,m),{},11,check))
        check.assert_not_called()

    def test_all_sources_skip_existing_even_with_force(self):
        for event,discovery in [('schedule','true'),('schedule','false'),('workflow_dispatch','false')]:
            with patch.dict(os.environ,GITHUB_EVENT_NAME=event,DISCOVERY_ONLY=discovery,FORCE='true'):
                self.assertIn('已有课程',preflight.decide(at(12,0),{},11,lambda _:10))
                self.assertIsNone(preflight.decide(at(12,0),{},11,lambda _:None))
                self.assertIn('无法确认',preflight.decide(at(12,0),{},11,Mock(side_effect=OSError())))

    def test_two_preflights_one_winner(self):
        def get(path):
            if '/jobs?' in path:
                return {'jobs':[dict(name='preflight',status='in_progress')]}
            return {'workflow_runs':[dict(id=10,status='in_progress'),dict(id=11,status='in_progress')]}
        self.assertIsNone(preflight.occupied(10,get))
        self.assertEqual(preflight.occupied(11,get),10)

    def test_rerun_older_than_running_watch(self):
        get=Mock(side_effect=[{'workflow_runs':[dict(id=15,status='in_progress')]},
                              {'jobs':[dict(name='watch',status='in_progress')]}])
        self.assertEqual(preflight.occupied(9,get),15)

    def test_stale_queue_or_crossing_night_cannot_start(self):
        with patch.dict(os.environ,FORCE='true'):
            self.assertIsNone(preflight.after_lock(at(14,0),{},str(int(at(13,59).timestamp()))))
            self.assertIn('过期',preflight.after_lock(at(14,0),{},int(at(13,55).timestamp())))
            self.assertIn('夜间',preflight.after_lock(at(21,0),{},int(at(20,59).timestamp())))
            self.assertTrue(preflight.after_lock(at(12,0),{},''))

    def test_single_fixed_lock(self):
        workflow=(Path(__file__).resolve().parents[1]/'.github/workflows/cx-watch.yml').read_text('utf8')
        self.assertIn('    concurrency:\n      group: cx-watch\n      cancel-in-progress: false',workflow)
        self.assertEqual(workflow.count('run: python3 scripts/preflight.py'),2)
        self.assertIn('PREFLIGHT_ISSUED: ${{ needs.preflight.outputs.issued }}',workflow)
