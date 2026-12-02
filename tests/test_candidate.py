import copy
import unittest
from polydev.qa.candidate import candidate_review, evaluate, pr_scope
from polydev.qa.gqa import GQAError, GQAClient
from polydev.github import merge_pr, GitHub
from test_github import FakeAPI, SHA, REPO
from unittest.mock import patch

PROJECT='11111111-1111-1111-1111-111111111111'
REVIEW='22222222-2222-2222-2222-222222222222'
BASE='b'*40

class API(FakeAPI):
    def __init__(self):
        super().__init__(); self.files=[{'filename':'app.py','status':'modified'}];self.base_sha=BASE
    def pr(self,n):
        p=super().pr(n);p['changed_files']=len(self.files);p['base']['sha']=self.base_sha;return p
    def pr_files(self,n,count): return self.files

class GQA:
    def __init__(self):
        self.data={'id':REVIEW,'project_id':PROJECT,'repository':REPO,'commit_sha':SHA,'status':'completed',
          'files_reviewed':['app.py'],'findings':[],'severity_counts':{},'coverage_gaps':[],'discarded_unverifiable':0,'files_skipped':3}
        self.created=[]
    def projects(self): return [{'id':PROJECT,'repo_url':'https://github.com/'+REPO}]
    def review(self,p,r): return self.data
    def start_code_review(self,p,**kwargs): self.created.append(kwargs);return {'id':REVIEW,'project_id':PROJECT}

class CandidateTests(unittest.TestCase):
    def setUp(self): self.api=API();self.gqa=GQA()
    def result(self,**kw): return candidate_review(self.api,1,'main',SHA,PROJECT,client=self.gqa,**kw)
    def test_exact_review_passes_but_not_release_or_execution(self):
        r=self.result(review_id=REVIEW);self.assertEqual(r['verdict'],'candidate_review_passed');self.assertFalse(r['tests_executed']);self.assertFalse(r['release_approved'])
    def test_stale_sha(self):
        self.gqa.data['commit_sha']='d'*40;self.assertEqual(self.result(review_id=REVIEW)['verdict'],'blocked')
    def test_wrong_project(self):
        self.gqa.data['project_id']=REVIEW;self.assertEqual(self.result(review_id=REVIEW)['verdict'],'blocked')
    def test_uncovered(self):
        self.api.files.append({'filename':'other.py','status':'added'});self.assertEqual(self.result(review_id=REVIEW)['uncovered_paths'],['other.py'])
    def test_rename_blocks(self):
        self.api.files[0]['status']='renamed';self.assertEqual(self.result(review_id=REVIEW)['verdict'],'blocked')
    def test_material_finding(self):
        self.gqa.data['findings']=[{'id':'CR-001','severity':'medium','file':'app.py','title':'Bug','suggested_test':'Test bug','status':'suspected'}];self.gqa.data['severity_counts']={'medium':1}
        self.assertEqual(self.result(review_id=REVIEW)['verdict'],'blocked')
    def test_count_mismatch_and_discarded(self):
        self.gqa.data['severity_counts']={'high':1};self.assertEqual(self.result(review_id=REVIEW)['verdict'],'blocked')
        self.gqa.data['severity_counts']={};self.gqa.data['discarded_unverifiable']=1;self.assertEqual(self.result(review_id=REVIEW)['verdict'],'blocked')
    def test_coverage_gap(self):
        self.gqa.data['coverage_gaps']=[{'area':'API','reason':'gap','suggested_tests':['Test API']}];self.assertEqual(self.result(review_id=REVIEW)['verdict'],'blocked')
    def test_new_requires_approval_and_pins_sha_and_paths(self):
        with self.assertRaises(ValueError): self.result()
        self.assertFalse(self.gqa.created);self.result(approve=True)
        self.assertEqual(self.gqa.created[0]['commit_sha'],SHA);self.assertEqual(self.gqa.created[0]['required_paths'],['app.py'])
    def test_merge_gate(self):
        self.gqa.data['commit_sha']='d'*40
        opts=dict(approve_merge=True,gqa_project=PROJECT,gqa_review_id=REVIEW,gqa_client=self.gqa)
        self.assertFalse(merge_pr(self.api,1,'main',SHA,['test'],**opts)['merged']);self.assertFalse(self.api.merges)
        self.gqa.data['commit_sha']=SHA;self.assertTrue(merge_pr(self.api,1,'main',SHA,['test'],**opts)['merged'])
    def test_missing_pair(self):
        with self.assertRaises(ValueError): merge_pr(self.api,1,'main',SHA,['test'],approve_merge=True,gqa_project=PROJECT)
    def test_scope_changed(self):
        old=self.gqa.review
        def change(*a): self.api.base_sha='c'*40;return old(*a)
        self.gqa.review=change
        with self.assertRaises(GQAError): self.result(review_id=REVIEW)
    def test_invalid_payload(self):
        c=GQAClient(password='example')
        with self.assertRaises(GQAError): c.start_code_review(PROJECT,focus='',approve=True,commit_sha='main')
        with self.assertRaises(GQAError): c.start_code_review(PROJECT,focus='',approve=True,commit_sha=SHA,required_paths=['a','a'])
    def test_payload_sent(self):
        c=GQAClient(password='example');c._authenticated=True
        with patch.object(c,'_request',return_value={}) as req:
            c.start_code_review(PROJECT,focus='focus',approve=True,commit_sha=SHA,required_paths=['app.py'])
            self.assertEqual(req.call_args.args[1],{'focus':'focus','commit_sha':SHA,'required_paths':['app.py']})

if __name__=='__main__': unittest.main()
