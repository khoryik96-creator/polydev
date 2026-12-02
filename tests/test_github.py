import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from polydev.github import deliver, ci_status, merge_pr, DeliveryError, _ci, _digest
from polydev.workflow import _snapshot

REPO='example/sample'
SHA='a'*40
BASE_SHA='d'*40
BRANCH='polydev/fix-0123456789ab'

class FakeAPI:
    repo=REPO
    def __init__(self,sha=SHA):
        self.head=sha; self.draft=False; self.state='clean'; self.mergeable=True; self.merges=[]; self.created=[]
        self.base_sha=BASE_SHA
        self.runs=[{'head_sha':sha,'name':'test','status':'completed','conclusion':'success'}]
        self.statuses=[]
    def pr(self,n):
        return {'number':n,'state':'open','draft':self.draft,'mergeable':self.mergeable,'mergeable_state':self.state,
                'head':{'repo':{'full_name':REPO},'ref':BRANCH,'sha':self.head},
                'base':{'repo':{'full_name':REPO},'ref':'main','sha':self.base_sha}}
    def checks(self,sha):
        return {'total_count':len(self.runs),'check_runs':self.runs},{'sha':sha,'total_count':len(self.statuses),'statuses':self.statuses}
    def merge(self,n,sha,method):
        self.merges.append((n,sha,method)); return {'merged':True,'sha':'b'*40}
    def create_pr(self,branch,base,title,body):
        self.created.append((branch,base,title,body)); p=self.pr(7); p['draft']=True; p['head']['ref']=branch
        p['head']['sha']=body.split('Candidate: `')[1].split('`')[0]; return p

class CITests(unittest.TestCase):
    def setUp(self): self.api=FakeAPI()
    def test_success_and_explicit_merge(self):
        with self.assertRaises(ValueError): merge_pr(self.api,1,'main',SHA,['test'])
        self.assertFalse(self.api.merges)
        self.assertTrue(merge_pr(self.api,1,'main',SHA,['test'],approve_merge=True)['merged'])
        self.assertEqual(self.api.merges,[(1,SHA,'squash')])
    def test_missing_failed_pending_and_duplicate_block(self):
        for records in ([],[dict(self.api.runs[0],conclusion='failure')],[dict(self.api.runs[0],status='in_progress')],self.api.runs*2):
            self.api.runs=records
            self.assertFalse(merge_pr(self.api,1,'main',SHA,['test'],approve_merge=True)['merged'])
        self.assertFalse(self.api.merges)
    def test_stale_head(self):
        self.api.head='c'*40
        with self.assertRaises(DeliveryError): ci_status(self.api,1,'main',SHA,['test'])
    def test_draft_and_conflict_block(self):
        self.api.draft=True
        self.assertFalse(merge_pr(self.api,1,'main',SHA,['test'],approve_merge=True)['merged'])
        self.api.draft=False; self.api.mergeable=False; self.api.state='dirty'
        self.assertFalse(merge_pr(self.api,1,'main',SHA,['test'],approve_merge=True)['merged'])
        self.assertFalse(self.api.merges)
    def test_truncation_and_wrong_sha(self):
        r,s=self.api.checks(SHA); r['total_count']=101
        with self.assertRaises(DeliveryError): _ci(r,s,SHA,['test'])
        r,s=self.api.checks(SHA); s['sha']='c'*40
        with self.assertRaises(DeliveryError): _ci(r,s,SHA,['test'])
    def test_legacy_status_failure(self):
        self.api.statuses=[{'context':'security','state':'failure'}]
        self.assertFalse(ci_status(self.api,1,'main',SHA,['test'])['ci']['passed'])
    def test_legacy_status_success(self):
        self.api.statuses=[{'context':'security','state':'success'}]
        self.assertTrue(ci_status(self.api,1,'main',SHA,['test','security'])['ci']['passed'])

    def test_merge_blocks_when_ci_is_rerun_after_gqa_review(self):
        def passing_review(*args, **kwargs):
            self.api.runs = [dict(self.api.runs[0], status='in_progress')]
            return {'verdict': 'candidate_review_passed', 'base_sha': BASE_SHA}

        with patch('polydev.qa.candidate.candidate_review', side_effect=passing_review):
            result = merge_pr(self.api, 1, 'main', SHA, ['test'], approve_merge=True,
                              gqa_project='project', gqa_review_id='review')
        self.assertFalse(result['merged'])
        self.assertFalse(result['ci']['passed'])
        self.assertEqual(result['ci']['checks'], [{'name': 'test', 'states': ['pending']}])
        self.assertFalse(self.api.merges)

    def test_merge_blocks_when_pr_base_moves(self):
        before = self.api.pr(1)
        self.api.base_sha = 'e' * 40
        with patch.object(self.api, 'pr', side_effect=[before, self.api.pr(1)]):
            with self.assertRaisesRegex(DeliveryError, 'Base changed before merge'):
                merge_pr(self.api, 1, 'main', SHA, ['test'], approve_merge=True)
        self.assertFalse(self.api.merges)

    def test_merge_blocks_gqa_evidence_for_another_base(self):
        review = {'verdict': 'candidate_review_passed', 'base_sha': 'e' * 40}
        with patch('polydev.qa.candidate.candidate_review', return_value=review):
            with self.assertRaisesRegex(DeliveryError, 'Base changed between CI and GQA'):
                merge_pr(self.api, 1, 'main', SHA, ['test'], approve_merge=True,
                         gqa_project='project', gqa_review_id='review')
        self.assertFalse(self.api.merges)

    def test_merge_rejects_missing_base_sha(self):
        self.api.base_sha = None
        with self.assertRaisesRegex(DeliveryError, 'PR base SHA missing or invalid'):
            merge_pr(self.api, 1, 'main', SHA, ['test'], approve_merge=True)
        self.assertFalse(self.api.merges)

class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'work'; self.remote=Path(self.tmp.name)/'remote.git'
        self.root.mkdir(); self.git('init','-b','main'); self.git('config','user.name','Test');self.git('config','user.email','test@example.invalid')
        self.git('config','commit.gpgsign','false'); self.git('config','core.autocrlf','false')
        (self.root/'app.py').write_text('answer=1\n'); (self.root/'.gitignore').write_text('.polydev/\n')
        self.git('add','.');self.git('commit','-m','initial')
        subprocess.run(['git','init','--bare',str(self.remote)],check=True,capture_output=True)
        self.git('remote','add','origin',str(self.remote));self.git('push','origin','main')
        self.api=FakeAPI()
    def git(self,*args):
        return subprocess.run(['git',*args],cwd=self.root,check=True,capture_output=True).stdout.decode().strip()
    def developer(self,root,task,model,**opts):
        (root/'app.py').write_text('answer=2\n')
        return {'verdict':'candidate_verified','head':self.git('rev-parse','HEAD'),'candidate_digest':_digest(_snapshot(root)),'changed_paths':['app.py']}
    def run_delivery(self,developer=None,**kwargs):
        opts=dict(repo=REPO,base='main',title='Fix answer',approve_branch=True,approve_publish=True,api=self.api,developer=developer or self.developer,approve_writes=True,allow_exec=True,share_context=True)
        opts.update(kwargs)
        # Only origin validation is mocked: real local Git operations and bare remote push.
        with patch('polydev.github._origin'):
            return deliver(self.root,'Fix answer','fake',**opts)
    def test_real_commit_and_bare_remote_publish(self):
        out=self.run_delivery(); self.assertEqual(out['status'],'draft_pr_created',out)
        self.assertEqual(self.git('ls-remote','origin','refs/heads/'+out['branch']).split()[0],out['commit_sha'])
        self.assertEqual(self.git('show','HEAD:app.py'),'answer=2');self.assertEqual(len(self.api.created),1)
    def test_no_publish_without_approval(self):
        out=self.run_delivery(approve_publish=False); self.assertEqual(out['status'],'verified_local_only');self.assertFalse(out['published']);self.assertFalse(self.api.created)
        self.assertEqual(self.git('status','--porcelain'),'M app.py')
    def test_delivery_keeps_parent_token_and_filters_git_environment(self):
        self.git('config', 'core.hooksPath', str(self.root / '.git' / 'test-hooks'))
        settings = {
            'POLYDEV_GITHUB_TOKEN': 'test-token',
            'polydev_github_token': 'test-token',
            'GIT_ASKPASS': 'test-credential-helper',
        }

        def blocked_developer(*args, **kwargs):
            self.assertEqual(os.environ['POLYDEV_GITHUB_TOKEN'], settings['POLYDEV_GITHUB_TOKEN'])
            return {'verdict': 'blocked'}

        with patch.dict(os.environ, settings), patch.object(subprocess, 'run', wraps=subprocess.run) as git:
            result = self.run_delivery(blocked_developer, approve_publish=False)
            self.assertEqual(os.environ['POLYDEV_GITHUB_TOKEN'], settings['POLYDEV_GITHUB_TOKEN'])
        self.assertEqual(result['status'], 'blocked')
        self.assertIn('ls-files', [call.args[0][1] for call in git.call_args_list])
        for call in git.call_args_list:
            env = call.kwargs['env']
            self.assertNotIn('POLYDEV_GITHUB_TOKEN', {key.upper() for key in env})
            self.assertEqual(env['GIT_ASKPASS'], settings['GIT_ASKPASS'])

    def test_blocked_development_not_pushed(self):
        out=self.run_delivery(lambda *a,**kw:{'verdict':'blocked'});self.assertEqual(out['status'],'blocked');self.assertFalse(self.api.created)
    def test_digest_mismatch(self):
        def mutate(*a,**kw):
            out=self.developer(*a,**kw);(self.root/'app.py').write_text('answer=3\n');return out
        out=self.run_delivery(mutate); self.assertEqual(out['status'],'blocked');self.assertFalse(out['published'])
    def test_missing_branch_approval(self):
        with self.assertRaises(ValueError): self.run_delivery(approve_branch=False)
        self.assertEqual(self.git('branch','--show-current'),'main')
    def test_mismatched_remote_refused(self):
        with self.assertRaises(DeliveryError):
            deliver(self.root,'fix','fake',repo=REPO,base='main',title='Fix',approve_branch=True,approve_writes=True,allow_exec=True,share_context=True,developer=self.developer)
    def test_dirty_tree_refused(self):
        (self.root/'app.py').write_text('dirty')
        with self.assertRaises(DeliveryError): self.run_delivery()
    def test_filter_transformation_refused(self):
        # Keep the baseline bytes, including any Windows CRLF, unchanged.
        filter_code = 'import sys; sys.stdout.buffer.write(sys.stdin.buffer.read().replace(b"2", b"9"))'
        clean_filter = shlex.join([Path(sys.executable).as_posix(), '-c', filter_code])
        self.git('config', 'filter.strip.clean', clean_filter)
        self.git('config', 'filter.strip.required', 'true')
        (self.root / '.gitattributes').write_bytes(b'app.py filter=strip\n')
        self.git('add', '.gitattributes')
        self.git('commit', '-m', 'filter')
        self.git('push', 'origin', 'main')
        self.assertEqual(self.git('status', '--porcelain'), '')

        result = self.run_delivery()

        self.assertEqual(result['status'], 'blocked', result)
        self.assertIn('Staged content', result['reason'])
        self.assertEqual(self.git('show', ':app.py'), 'answer=9')
        self.assertFalse(result['published'])

if __name__=='__main__': unittest.main()
