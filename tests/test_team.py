import json
import unittest
import test_workflow as fixtures
from test_workflow import response, call, write_round, review_round
from polydev.team import route, aggregate, plan_result

# Reuse fixture helpers without inheriting/rerunning all legacy test cases.
class TeamTests(unittest.TestCase):
    setUp = fixtures.WorkflowTests.setUp
    git = fixtures.WorkflowTests.git
    run_flow = fixtures.WorkflowTests.run_flow

    def architect(self):
        return [response(call('read_file',path='app.py')),response(text=json.dumps({'steps':['Change answer'],'risks':['Regression'],'acceptance':['Answer equals 2']}))]

    def test_route_task_and_paths(self):
        selected=route('Optimize login API and database queries',['web/page.tsx','deploy/Dockerfile'])
        self.assertEqual({r['role'] for r in selected},{'security','database','backend','frontend','performance','devops','qa'})
        self.assertEqual(route('Fix typo')[0]['role'],'qa')
        self.assertIn('security',{r['role'] for r in route('Fix typo',previous=selected)})

    def test_full_team_pass(self):
        report,fake=self.run_flow(self.architect()+write_round(2)+review_round()+review_round()+review_round(),team=True)
        self.assertEqual(report['verdict'],'candidate_verified',report)
        self.assertEqual(report['team']['architect']['status'],'ready')
        self.assertEqual([r['role'] for r in report['rounds'][0]['specialist_reviews']],['backend','qa'])
        starts=[r for r in fake.requests if 'previous_response_id' not in r]
        self.assertEqual(len(starts),5)
        for i in (0,2,3,4):
            self.assertNotIn('write_file',[x['name'] for x in starts[i]['tools']])
        self.assertFalse(report['release_approved'])

    def test_specialist_rejects_then_repair(self):
        repair=[response(call('read_file',path='app.py')),response(call('write_file',path='app.py',content='def answer():\n    return 2\n')),response(text='repair')]
        report,_=self.run_flow(self.architect()+write_round(2)+review_round()+review_round('changes_required',['app.py:1 review issue'])+review_round()+repair+review_round()*3,team=True)
        self.assertEqual(report['verdict'],'candidate_verified',report)
        self.assertEqual(report['rounds'][0]['team_verdict'],'changes_required')
        self.assertEqual(report['rounds'][1]['team_verdict'],'pass')

    def test_specialist_unread_cannot_pass(self):
        report,_=self.run_flow(self.architect()+write_round(2)+review_round()+review_round(read=False)+review_round(),team=True,max_rounds=1)
        self.assertEqual(report['verdict'],'blocked')
        self.assertEqual(report['rounds'][0]['team_verdict'],'inconclusive')

    def test_architect_without_read_blocks(self):
        report,_=self.run_flow(self.architect()[1:],team=True)
        self.assertEqual(report['changed_paths'],[])
        self.assertIn('Architect plan inconclusive',report['reason'])

    def test_expanded_route_exceeds_budget(self):
        report,_=self.run_flow(self.architect()+write_round(2),team=True,max_specialists=1)
        self.assertIn('additional specialists',report['reason'])
        self.assertEqual(report['changed_paths'],['app.py'])

    def test_missing_or_wrong_role_never_passes(self):
        selected=route('login')
        self.assertEqual(aggregate([{'role':'qa','verdict':'pass'}],selected),'inconclusive')
        self.assertEqual(aggregate([{'role':'security','verdict':'pass'},{'role':'qa','verdict':'inconclusive'}],selected),'inconclusive')

    def test_architect_malformed(self):
        self.assertEqual(plan_result({'finished':True,'read_paths':['x'],'text':'{}'})['status'],'inconclusive')

    def test_team_does_not_review_failed_checks(self):
        report,_=self.run_flow(self.architect()+write_round(1),team=True,max_rounds=1)
        self.assertEqual(report['verdict'],'blocked')
        self.assertNotIn('specialist_reviews',report['rounds'][0])

    def test_specialist_attempted_write_blocks_pass(self):
        denied=[response(call('write_file',path='app.py',content='bad'))]+review_round()
        report,_=self.run_flow(self.architect()+write_round(2)+review_round()+denied+review_round(),team=True,max_rounds=1)
        self.assertEqual(report['rounds'][0]['team_verdict'],'inconclusive')
        self.assertEqual((self.root/'app.py').read_text(),'def answer(): return 2\n')
