"""Read-only evidence gate for an exact published PR candidate.

Review opinions are not execution evidence. Never infer a pass from old fixture
runs, partial model output, or an empty finding list without coverage.
"""
from __future__ import annotations

import re
import time
from .gqa import GQAClient, GQAError, _uuid

_SHA = re.compile(r'[0-9a-f]{40}')
_SEVERITIES = {'critical', 'high', 'medium', 'low', 'info'}


def _repo(value):
    from ..workflow import _github_repo
    return _github_repo(value) if isinstance(value, str) else None


def _matches(client, project, repo):
    _uuid(project)
    matches = [p for p in client.projects() if isinstance(p, dict) and p.get('id') == project]
    if len(matches) != 1 or _repo(matches[0].get('repo_url')) != repo:
        raise GQAError('GQA project does not match the PR repository')


def _path(value):
    return (isinstance(value, str) and 0 < len(value) <= 1024 and '\\' not in value
            and all(p not in {'', '.', '..'} for p in value.split('/'))
            and not any(ord(c) < 32 for c in value))


def pr_scope(api, number, base, sha):
    from ..github import _pr_identity, _sha, _number
    _sha(sha); _number(number)
    before = api.pr(number)
    if _pr_identity(before, api.repo, base) != sha or before.get('state') != 'open':
        raise GQAError('PR is not open at the requested exact commit')
    count = before.get('changed_files')
    base_sha = before.get('base', {}).get('sha')
    if type(count) is not int or not 1 <= count <= 300 or not isinstance(base_sha, str) or not _SHA.fullmatch(base_sha):
        raise GQAError('PR file count/base SHA missing or exceeds 300-file review bound')
    records = api.pr_files(number, count)
    if not isinstance(records, list) or len(records) != count:
        raise GQAError('PR changed-file inventory incomplete')
    paths = []; unsupported = []
    for rec in records:
        if not isinstance(rec, dict) or not _path(rec.get('filename')) or rec.get('status') not in {'added','modified','removed','renamed','copied','changed','unchanged'}:
            raise GQAError('Invalid PR file inventory')
        path = rec['filename']
        if path in paths:
            raise GQAError('Duplicate PR file inventory')
        paths.append(path)
        # The current GQA review engine cannot inspect removed blobs or prove a rename/deletion is safe.
        if rec['status'] not in {'added','modified'}:
            unsupported.append(path)
    after = api.pr(number)
    if (_pr_identity(after, api.repo, base) != sha or after.get('state') != 'open'
            or after.get('changed_files') != count or after.get('base',{}).get('sha') != base_sha):
        raise GQAError('PR changed while collecting candidate scope')
    return {'paths': sorted(paths), 'unsupported': sorted(unsupported), 'base_sha': base_sha}


def evaluate(review, *, repo, project, sha, review_id, scope):
    reasons = []; findings = []; uncovered = list(scope['paths']); gaps = []
    out = {'repository':repo,'project_id':project,'commit_sha':sha,'review_id':review_id,
           'base_sha':scope['base_sha'],'verdict':'blocked','reasons':reasons,'uncovered_paths':uncovered,
           'material_findings':findings,'coverage_gaps':gaps,'tests_executed':False,'release_approved':False}
    if not isinstance(review,dict) or review.get('id') != review_id or review.get('project_id') != project:
        reasons.append('Review identity mismatch'); return out
    if review.get('status') != 'completed':
        reasons.append('Review not completed'); return out
    if not isinstance(review.get('repository'),str) or review['repository'].lower() != repo or review.get('commit_sha') != sha:
        reasons.append('Review does not cover exact candidate commit; upgrade GQA if using its default-branch API'); return out
    reviewed = review.get('files_reviewed'); items = review.get('findings'); counts = review.get('severity_counts'); coverage = review.get('coverage_gaps')
    discarded = review.get('discarded_unverifiable'); skipped = review.get('files_skipped')
    if (not isinstance(reviewed,list) or not all(_path(p) for p in reviewed) or len(set(reviewed)) != len(reviewed)
            or not isinstance(items,list) or not isinstance(counts,dict) or not isinstance(coverage,list)
            or type(discarded) is not int or discarded < 0 or type(skipped) is not int or skipped < 0):
        reasons.append('Malformed or incomplete review evidence'); return out
    uncovered[:] = sorted(set(scope['paths']) - set(reviewed) | set(scope['unsupported']))
    observed = dict.fromkeys(_SEVERITIES,0)
    for f in items:
        if (not isinstance(f,dict) or not isinstance(f.get('severity'),str) or f['severity'] not in _SEVERITIES or f.get('file') not in reviewed
                or not isinstance(f.get('id'),str) or not f['id'] or not isinstance(f.get('title'),str)
                or not isinstance(f.get('suggested_test'),str)):
            reasons.append('Malformed finding evidence'); return out
        observed[f['severity']] += 1
        if f['severity'] in {'critical','high','medium'}:
            findings.append({k:f.get(k) for k in ('id','severity','file','line_start','line_end','title','status','suggested_test')})
    if any(k not in _SEVERITIES or type(v) is not int or v < 0 for k,v in counts.items()) or any(counts.get(k,0) != n for k,n in observed.items()):
        reasons.append('Severity counts do not match findings')
    if len({f['id'] for f in items}) != len(items): reasons.append('Duplicate finding identifiers')
    if uncovered: reasons.append('Changed paths not covered by GQA or unsupported change type')
    if findings: reasons.append('Material suspected findings require investigation and regression tests')
    if discarded: reasons.append('Unverifiable model findings were discarded; manual investigation required')
    if any(not isinstance(g,dict) or not isinstance(g.get('area'),str) or not isinstance(g.get('suggested_tests'),list) or any(not isinstance(t,str) for t in g['suggested_tests']) for g in coverage):
        reasons.append('Malformed coverage gaps')
    else:
        gaps.extend(coverage)
        if gaps: reasons.append('Model reported coverage gaps; resolve before using strict gate')
    out['files_skipped_repository_wide']=skipped
    if not reasons:
        out['verdict']='candidate_review_passed'
        out['caveat']='Exact-commit source review only; not proof of defect absence, test execution, or release safety.'
    return out


def candidate_review(api, number, base, sha, project, *, review_id=None, approve=False,
                     wait_seconds=0, focus='', client=None):
    if type(wait_seconds) is not int or not 0 <= wait_seconds <= 900:
        raise ValueError('Wait must be 0..900 seconds')
    if review_id is None and not approve:
        raise ValueError('Explicit approval is required to start a GQA candidate review')
    if review_id is not None and approve:
        raise ValueError('Choose a new approved review or an existing review ID, not both')
    scope = pr_scope(api,number,base,sha)
    client = client or GQAClient()
    _matches(client,project,api.repo)
    if review_id is None:
        if len(scope['paths']) > 80 or scope['unsupported']:
            raise GQAError('Candidate exceeds GQA file budget or includes deletion/rename; split or review manually')
        # Prioritize changed files but do not silently truncate the required coverage gate.
        prefix = 'Candidate review; prioritize changed files: ' + ', '.join(scope['paths'])
        created = client.start_code_review(project, focus=(prefix + '\n' + focus)[:1000], approve=True, commit_sha=sha, required_paths=scope['paths'])
        if created.get('project_id') != project: raise GQAError('New review project mismatch')
        review_id = _uuid(created.get('id',''))
    else:
        _uuid(review_id)
    deadline = time.monotonic()+wait_seconds
    while True:
        review = client.review(project,review_id)
        if review.get('status') != 'running' or time.monotonic() >= deadline: break
        time.sleep(min(5,max(0,deadline-time.monotonic())))
    if pr_scope(api,number,base,sha) != scope:
        raise GQAError('PR scope changed during review')
    return evaluate(review,repo=api.repo,project=project,sha=sha,review_id=review_id,scope=scope)
