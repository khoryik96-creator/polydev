import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from polydev.workflow import develop, CandidateWorkspace, _review_result, _github_repo, _passed
from polydev.workspace import WorkspaceError


def call(name, **args):
    return SimpleNamespace(type='function_call', name=name, arguments=json.dumps(args), call_id='call')


def response(*calls, text=''):
    return SimpleNamespace(output=list(calls), output_text=text, id='response')


class Fake:
    def __init__(self, responses):
        self.queue = list(responses)
        self.requests = []
        self.responses = self

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return self.queue.pop(0)


def write_round(value):
    return [response(call('read_file',path='app.py')),
            response(call('write_file',path='app.py',content=f'def answer(): return {value}\n')),
            response(text='Implemented candidate')]


def review_round(verdict='pass', findings=None, read=True):
    return ([response(call('read_file',path='app.py'))] if read else []) + [response(text=json.dumps({'verdict':verdict,'findings':findings or [],'summary':'Review complete'}))]


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git('init','-q')
        (self.root/'.gitignore').write_text('.polydev/\n__pycache__/\n')
        (self.root/'app.py').write_text('def answer(): return 0\n')
        (self.root/'tests').mkdir()
        (self.root/'tests/test_answer.py').write_text('import unittest\nfrom app import answer\nclass TestAnswer(unittest.TestCase):\n    def test_answer(self): self.assertEqual(answer(), 2)\n')
        self.git('add','.')
        self.git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture')
        self.git('remote','add','origin','https://github.com/example/sample.git')

    def git(self,*args):
        return subprocess.run(['git',*args],cwd=self.root,check=True,capture_output=True).stdout

    def run_flow(self,responses,**kwargs):
        fake = Fake(responses)
        opts = dict(checks=['python-unittest'],approve_writes=True,allow_exec=True,share_context=True,client=fake)
        opts.update(kwargs)
        return develop(self.root,'Fix answer to return 2','fake',**opts),fake

    def test_real_failed_baseline_repair_and_independent_review(self):
        report,fake=self.run_flow(write_round(1)+write_round(2)+review_round())
        self.assertEqual(report['verdict'],'candidate_verified',report)
        self.assertEqual(report['baseline'][0]['exit_code'],1)
        self.assertEqual(len(report['rounds']),2)
        self.assertEqual(report['rounds'][0]['checks'][0]['exit_code'],1)
        self.assertEqual(report['rounds'][1]['checks'][0]['exit_code'],0)
        self.assertFalse(report['release_approved'])
        self.assertEqual(report['changed_paths'],['app.py'])
        self.assertEqual(report['head'],self.git('rev-parse','HEAD').decode().strip())
        reviewer_request=fake.requests[-2]
        self.assertNotIn('previous_response_id',reviewer_request)
        self.assertNotIn('write_file',[t['name'] for t in reviewer_request['tools']])

    def test_review_rejection_then_repair(self):
        report,_=self.run_flow(write_round(2)+review_round('changes_required',['app.py:1: improve clarity'])+
                               [response(call('read_file',path='app.py')),response(call('write_file',path='app.py',content='def answer():\n    return 2\n')),response(text='repair')]+review_round())
        self.assertEqual(report['verdict'],'candidate_verified',report)
        self.assertEqual(len(report['rounds']),2)

    def test_no_changes_blocked(self):
        report,_=self.run_flow([response(text='Done')])
        self.assertEqual(report['verdict'],'blocked')
        self.assertIn('No visible',report['reason'])

    def test_false_review_pass_without_read_blocked(self):
        report,_=self.run_flow(write_round(2)+review_round(read=False),max_rounds=1)
        self.assertEqual(report['rounds'][0]['review']['verdict'],'inconclusive')
        self.assertEqual(report['verdict'],'blocked')

    def test_failed_checks_never_pass(self):
        report,_=self.run_flow(write_round(1),max_rounds=1)
        self.assertEqual(report['verdict'],'blocked')
        self.assertNotIn('review',report['rounds'][0])

    def test_preflight_requires_consent_and_clean_tree(self):
        with self.assertRaises(ValueError):
            self.run_flow([],share_context=False)
        (self.root/'app.py').write_text('dirty')
        with self.assertRaisesRegex(ValueError,'clean Git'):
            self.run_flow([])

    def test_existing_tests_and_configs_cannot_be_modified(self):
        ws=CandidateWorkspace(self.root,set())
        for path in ['tests/test_answer.py','.gitignore','pyproject.toml','package.json','new.sh','tests/conftest.py','tests/__init__.py']:
            with self.subTest(path=path),self.assertRaises(WorkspaceError):
                ws.write_file(path,'bad')
        (self.root/'__pycache__').mkdir(exist_ok=True)
        (self.root/'__pycache__/ignored.py').write_text('ignored')
        with self.assertRaises(WorkspaceError):
            ws.write_file('__pycache__/ignored.py','changed')
        self.assertTrue(ws.write_file('tests/test_new.py','# regression test\n')['written'])
        with self.assertRaises(WorkspaceError):
            ws.write_file('tests/test_new.py','changed')

    def test_git_ignore_checks_do_not_inherit_github_api_token(self):
        with patch.dict(os.environ, {'polydev_github_token': 'test-token'}), \
                patch.object(subprocess, 'run', wraps=subprocess.run) as run:
            report, _ = self.run_flow(write_round(2) + review_round())
        self.assertEqual(report['verdict'], 'candidate_verified')
        ignore_calls = [call for call in run.call_args_list if call.args[0][:2] == ['git', 'check-ignore']]
        self.assertEqual([call.args[0][-1] for call in ignore_calls], ['.polydev/', 'app.py'])
        for call in ignore_calls:
            self.assertNotIn('POLYDEV_GITHUB_TOKEN', {key.upper() for key in call.kwargs['env']})

    def test_check_mutation_detected(self):
        def mutate(root, names):
            (root/'app.py').write_text('changed by test')
            return [{'executed':True,'exit_code':0}]
        with patch('polydev.workflow._checks',side_effect=mutate):
            report,_=self.run_flow([])
        self.assertIn('Baseline checks altered',report['reason'])

    def test_gqa_mismatch_blocks_candidate(self):
        gqa=SimpleNamespace(projects=lambda:[{'id':'p','repo_url':'https://github.com/example/other'}])
        report,_=self.run_flow(write_round(2)+review_round(),gqa_project='p',gqa_client=gqa)
        self.assertEqual(report['verdict'],'review_required')
        self.assertFalse(report['gqa']['candidate_verified'])

    def test_gqa_historical_not_attestation(self):
        gqa=SimpleNamespace(projects=lambda:[{'id':'p','repo_url':'https://github.com/example/sample'}],quality=lambda p:dict(sample_runs=2,scenarios=1,failing=0,regressions=0,infrastructure_failures=0),reviews=lambda p:[{'status':'completed','severity_counts':{'critical':0,'high':0}}])
        report,_=self.run_flow(write_round(2)+review_round(),gqa_project='p',gqa_client=gqa)
        self.assertEqual(report['verdict'],'candidate_verified')
        self.assertFalse(report['gqa']['candidate_verified'])

    def test_interrupted_provider_retains_edits(self):
        report,_=self.run_flow(write_round(2)[:-1])
        self.assertEqual(report['verdict'],'blocked')
        self.assertIn('interrupted',report['reason'])
        self.assertEqual(report['changed_paths'],['app.py'])

    def test_tool_budget(self):
        report,_=self.run_flow(write_round(2),max_steps=1)
        self.assertIn('budget exhausted',report['reason'])
        self.assertEqual(report['verdict'],'blocked')

    def test_missing_check_infrastructure(self):
        with patch('polydev.workflow._checks',return_value=[{'executed':True,'error':'missing executable'}]):
            report,_=self.run_flow([])
        self.assertIn('infrastructure',report['reason'])

    def test_git_url_and_evidence_validation(self):
        self.assertEqual(_github_repo('git@github.com:Example/Sample.git'),'example/sample')
        self.assertIsNone(_github_repo('https://github.com.evil.test/example/sample'))
        self.assertFalse(_passed([{'executed':True,'exit_code':False}]))
        self.assertFalse(_passed([{'executed':True,'exit_code':0,'check':'python-unittest','stderr':'Ran 0 tests in 0.0s'}]))
        self.assertEqual(_review_result({'finished':True,'text':'{}','read_paths':[]},['app.py'])['verdict'],'inconclusive')
