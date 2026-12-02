"""Approval-gated GitHub delivery for trusted repositories, not a deployment tool."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from .workflow import _git_environment, _github_repo, _snapshot, _changed, develop

_SHA = re.compile(r'[0-9a-f]{40}')
_REPO = re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+')
_BRANCH = re.compile(r'polydev/[a-z0-9-]{1,50}-[0-9a-f]{12}')


class DeliveryError(RuntimeError):
    """Safe-to-display failure. No raw Git or HTTP response bodies."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise DeliveryError('GitHub API redirect refused')


class GitHub:
    def __init__(self, repository: str, token: str | None = None):
        if not _REPO.fullmatch(repository) or any(p in {'.','..'} for p in repository.split('/')):
            raise ValueError('Expected owner/repository')
        self.repo = repository.lower()
        self._token = token if token is not None else os.getenv('POLYDEV_GITHUB_TOKEN', '')
        if not self._token or any(c.isspace() for c in self._token):
            raise DeliveryError('Set POLYDEV_GITHUB_TOKEN to a scoped GitHub token')
        self._opener = urllib.request.build_opener(NoRedirect())

    def request(self, path: str, method='GET', data=None):
        url = 'https://api.github.com/repos/' + self.repo + path
        req = urllib.request.Request(url, method=method, data=json.dumps(data).encode() if data is not None else None,
            headers={'Authorization':'Bearer '+self._token,'Accept':'application/vnd.github+json',
                     'X-GitHub-Api-Version':'2022-11-28','Content-Type':'application/json','User-Agent':'PolyDev/0.6'})
        try:
            with self._opener.open(req,timeout=25) as response:
                raw=response.read(4_000_001)
                if len(raw)>4_000_000:
                    raise DeliveryError('GitHub response too large; stopped')
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            raise DeliveryError(f'GitHub {method} returned HTTP {exc.code}; inspect repository permissions or PR state. Writes are not retried automatically.') from None
        except (OSError, ValueError) as exc:
            raise DeliveryError('GitHub request interrupted or invalid; confirm remote state before retrying') from None

    def create_pr(self, branch, base, title, body):
        return self.request('/pulls','POST',{'head':branch,'base':base,'title':title,'body':body,'draft':True})

    def pr(self, number):
        return self.request(f'/pulls/{_number(number)}')

    def pr_files(self, number, count):
        if type(count) is not int or not 1 <= count <= 300:
            raise ValueError("PR scope must be 1..300 files")
        records = []
        for page in range(1, (count+99)//100+1):
            batch = self.request(f"/pulls/{_number(number)}/files?per_page=100&page={page}")
            if not isinstance(batch,list) or len(batch) != min(100,count-len(records)):
                raise DeliveryError("Incomplete PR file listing")
            records.extend(batch)
        return records

    def checks(self, sha):
        sha=_sha(sha)
        runs=self.request(f'/commits/{sha}/check-runs?filter=latest&per_page=100')
        statuses=self.request(f'/commits/{sha}/status?per_page=100')
        return runs,statuses

    def merge(self, number, sha, method):
        return self.request(f'/pulls/{_number(number)}/merge','PUT',{'sha':_sha(sha),'merge_method':method})


def _sha(value):
    if not isinstance(value,str) or not _SHA.fullmatch(value):
        raise ValueError('Expected exact 40-character lowercase Git commit SHA')
    return value


def _number(value):
    if type(value) is not int or value<1:
        raise ValueError('Expected positive PR number')
    return value


def _git(root, *args, timeout=30):
    try:
        return subprocess.run(['git', *args],cwd=root,
            check=True,capture_output=True,timeout=timeout,
            env={**_git_environment(),'GIT_TERMINAL_PROMPT':'0'}).stdout
    except (OSError, subprocess.SubprocessError):
        raise DeliveryError(f'Git {args[0]} failed; inspect local/remote state before retrying') from None


def _text(root,*args,**kwargs):
    return _git(root,*args,**kwargs).decode('utf-8').strip()


def _origin(root,repo):
    fetch=_text(root,'remote','get-url','--all','origin').splitlines()
    push=_text(root,'remote','get-url','--push','--all','origin').splitlines()
    if len(fetch)!=1 or len(push)!=1 or _github_repo(fetch[0])!=repo or _github_repo(push[0])!=repo:
        raise DeliveryError('Origin fetch and push URLs must both identify the explicitly selected GitHub repository')


def _branch_ref(base):
    if not isinstance(base,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,120}',base) or '..' in base or '@{' in base or '//' in base or base.endswith(('/', '.')):
        raise ValueError('Invalid base branch')
    if base.startswith('polydev/'):
        raise ValueError('Base cannot be a PolyDev feature branch')
    return 'refs/heads/'+base


def _remote_head(root,ref):
    lines=_text(root,'ls-remote','--refs','origin',ref,timeout=90).splitlines()
    if not lines:
        return None
    if len(lines)!=1:
        raise DeliveryError('Unexpected remote ref response')
    parts=lines[0].split('\t')
    if len(parts)!=2 or parts[1]!=ref:
        raise DeliveryError('Unexpected remote ref response')
    return _sha(parts[0])


def _digest(snapshot):
    return hashlib.sha256(json.dumps(snapshot,sort_keys=True).encode()).hexdigest()


def _stage_exact(root, candidate, paths):
    # Stage only reviewed paths. A clean index before develop is mandatory.
    if _git(root,'diff','--cached','--name-only','-z'):
        raise DeliveryError('Unexpected staged changes')
    _git(root,'--literal-pathspecs','add','-A','--',*paths)
    staged={os.fsdecode(p) for p in _git(root,'diff','--cached','--name-only','--no-renames','-z').split(b'\0') if p}
    if staged!=set(paths):
        raise DeliveryError('Staged paths differ from verified paths; inspect retained index')
    # Confirm raw blob content (no CRLF/clean-filter transformation) and executable mode.
    for p in paths:
        if candidate.get(p) in (None,'missing'):
            continue
        record=_git(root,'--literal-pathspecs','ls-files','--stage','-z','--',p).split(b'\0')
        if len(record)!=2:
            raise DeliveryError('Unexpected staged entry')
        mode,oid,stage=record[0].split(b'\t',1)[0].split()
        data=_git(root,'cat-file','blob',oid.decode())
        permission, expected=candidate[p].split(':')
        if stage!=b'0' or mode not in (b'100644',b'100755') or (mode==b'100755')!=bool(int(permission)&0o100) or hashlib.sha256(data).hexdigest()!=expected:
            raise DeliveryError('Staged content/mode differs from reviewed bytes (possibly Git filters); stop')
    # Verify the entire candidate did not change during staging.
    live=_snapshot(root)
    wanted={p:v for p,v in candidate.items() if v!='missing'}
    if live!=wanted:
        raise DeliveryError('Working candidate changed during staging')
    return _text(root,'write-tree')


def deliver(root: Path, task: str, model: str, *, repo: str, base: str, title: str,
            approve_branch=False, approve_publish=False, api=None, developer=develop, **options):
    """Develop in a fresh branch and optionally publish a verified draft PR.

    No automatic retry of mutations. A blocked run preserves the worktree.
    """
    if not approve_branch or not all(options.get(k) for k in ('approve_writes','allow_exec','share_context')):
        raise ValueError('Explicit branch, writes, local execution and model context approvals required')
    if not isinstance(title,str) or not title.strip() or len(title)>120 or '\n' in title or '\r' in title:
        raise ValueError('PR title must be 1..120 characters on one line')
    if not _REPO.fullmatch(repo) or any(p in {'.','..'} for p in repo.split('/')):
        raise ValueError('Expected owner/repository')
    repo=repo.lower(); base_ref=_branch_ref(base)
    root=Path(root).expanduser().resolve(strict=True)
    if Path(_text(root,'rev-parse','--show-toplevel')).resolve()!=root:
        raise DeliveryError('Use repository root')
    if _git(root,'status','--porcelain=v1','-z','--untracked-files=all'):
        raise DeliveryError('Start with a clean repository')
    _origin(root,repo)
    if _text(root,'symbolic-ref','--short','HEAD')!=base:
        raise DeliveryError('Check out the selected base branch before starting')
    head=_sha(_text(root,'rev-parse','HEAD'))
    if _remote_head(root,base_ref)!=head:
        raise DeliveryError('Local base does not match the remote base; update manually')
    if approve_publish and api is None:
        api=GitHub(repo)
    if api is not None and api.repo!=repo:
        raise DeliveryError('API repository mismatch')
    original=_snapshot(root)
    slug=re.sub(r'[^a-z0-9]+','-',title.lower()).strip('-')[:42].strip('-') or 'change'
    branch=f'polydev/{slug}-{uuid.uuid4().hex[:12]}'
    _git(root,'switch','-c',branch)
    report={'repository':repo,'base':base,'base_sha':head,'branch':branch,'status':'blocked','published':False,'merged':False}
    try:
        result=developer(root,task,model,**options)
        report['development']=result
        if result.get('verdict')!='candidate_verified':
            report['reason']='Development did not produce a verified candidate; branch retained'
            return report
        if not approve_publish:
            report['status']='verified_local_only'; return report
        candidate=_snapshot(root); paths=_changed(original,candidate)
        if (not paths or result.get('head')!=head or result.get('candidate_digest')!=_digest(candidate)
                or result.get('changed_paths')!=paths or _text(root,'rev-parse','HEAD')!=head
                or _text(root,'symbolic-ref','--short','HEAD')!=branch):
            raise DeliveryError('Candidate or branch identity no longer matches verified result')
        tree=_stage_exact(root,candidate,paths)
        _git(root,'commit','-m',title)
        sha=_sha(_text(root,'rev-parse','HEAD')); report['commit_sha']=sha
        if (_text(root,'rev-parse','HEAD^{tree}')!=tree or _text(root,'rev-parse','HEAD^')!=head
                or _text(root,'symbolic-ref','--short','HEAD')!=branch
                or _git(root,'status','--porcelain=v1','-z','--untracked-files=all')):
            raise DeliveryError('Committed tree/parent or working tree differs from verified candidate')
        _origin(root,repo)
        if _remote_head(root,base_ref)!=head:
            raise DeliveryError('Remote base moved; revalidate against new base before publishing')
        ref='refs/heads/'+branch
        # An empty lease is compare-and-create, never overwrite an existing remote branch.
        _git(root,'push','--porcelain','--no-follow-tags','--no-recurse-submodules','--force-with-lease='+ref+':','origin',sha+':'+ref,timeout=120)
        report['published']=True
        if _remote_head(root,ref)!=sha:
            raise DeliveryError('Remote feature ref does not match committed candidate')
        pr=api.create_pr(branch,base,title,'PolyDev local candidate checks and independent review passed. Human review and GitHub CI are still required. GQA evidence, if present, is historical only.\n\nCandidate: `'+sha+'`')
        if not isinstance(pr,dict): raise DeliveryError('Unexpected PR creation response')
        report['pr_number']=_number(pr.get('number'))
        report['pr_url']=f'https://github.com/{repo}/pull/{report["pr_number"]}'
        if _pr_identity(pr,repo,base)!=sha or pr['head']['ref']!=branch or pr.get('draft') is not True:
            raise DeliveryError('Created PR identity or draft state could not be verified')
        report['status']='draft_pr_created'; return report
    except (ValueError, OSError, RuntimeError) as exc:
        report['reason']=str(exc) if isinstance(exc,DeliveryError) else 'Delivery interrupted ('+type(exc).__name__+'); inspect retained branch and remote state'
        return report


def _pr_identity(pr,repo,base):
    try:
        head=pr['head']; target=pr['base']
        if (head['repo']['full_name'].lower()!=repo or target['repo']['full_name'].lower()!=repo
                or target['ref']!=base or not _BRANCH.fullmatch(head['ref'])):
            raise ValueError()
        return _sha(head['sha'])
    except (KeyError,TypeError,AttributeError,ValueError):
        raise DeliveryError('PR must be a same-repository PolyDev branch into the specified base') from None


def _pr_base_sha(pr):
    try:
        return _sha(pr['base'].get('sha'))
    except ValueError:
        raise DeliveryError('PR base SHA missing or invalid') from None


def _ci(runs,statuses,sha,required):
    if not required or len(required)>30 or len(set(required))!=len(required) or any(not isinstance(n,str) or not n.strip() or len(n)>200 for n in required):
        raise ValueError('Specify 1..30 distinct required CI check/context names')
    seen={}; errors=[]
    for source,key in ((runs,'check_runs'),(statuses,'statuses')):
        if not isinstance(source,dict) or not isinstance(source.get(key),list) or type(source.get('total_count')) is not int or source['total_count']!=len(source[key]) or source['total_count']>100:
            raise DeliveryError('Incomplete or oversized CI evidence; inspect GitHub directly')
    if statuses.get('sha')!=sha: raise DeliveryError('Commit status SHA mismatch')
    for item in runs['check_runs']:
        if not isinstance(item,dict) or item.get('head_sha')!=sha: raise DeliveryError('Check run SHA mismatch')
        name=item.get('name'); state=item.get('conclusion') if item.get('status')=='completed' else 'pending'
        if not isinstance(name,str) or not name: raise DeliveryError('Invalid check name')
        seen.setdefault(name,[]).append(state)
    for item in statuses['statuses']:
        if not isinstance(item,dict) or not isinstance(item.get('context'),str) or not item['context']: raise DeliveryError('Invalid status context')
        seen.setdefault(item['context'],[]).append(item.get('state'))
    for name in required:
        if name not in seen: errors.append({'name':name,'reason':'missing'})
        elif seen[name]!=['success']: errors.append({'name':name,'reason':'ambiguous_or_not_success'})
    # Conservative: optional non-success checks also block, including neutral/skipped.
    for name,values in seen.items():
        if name not in required and values!=['success']: errors.append({'name':name,'reason':'ambiguous_or_not_success'})
    return {'passed':not errors,'checks':[{'name':n,'states':v} for n,v in sorted(seen.items())],'blockers':errors}


def ci_status(api, number, base, sha, required, *, wait_seconds=0, interval=5):
    _sha(sha); _branch_ref(base); _number(number)
    if not 0<=wait_seconds<=900 or not 1<=interval<=60: raise ValueError('Polling bounds exceeded')
    deadline=time.monotonic()+wait_seconds
    while True:
        pr=api.pr(number)
        if _pr_identity(pr,api.repo,base)!=sha: raise DeliveryError('PR head changed; inspect and approve the new SHA separately')
        if pr.get('state')!='open': raise DeliveryError('PR is not open')
        base_sha=_pr_base_sha(pr)
        ci=_ci(*api.checks(sha),sha,required)
        result={'repository':api.repo,'pr_number':number,'sha':sha,'base':base,'base_sha':base_sha,'draft':pr.get('draft'),
                'mergeable':pr.get('mergeable'),'mergeable_state':pr.get('mergeable_state'),'ci':ci,'merged':False}
        if ci['passed'] or time.monotonic()>=deadline:
            return result
        time.sleep(min(interval,max(0,deadline-time.monotonic())))


def merge_pr(api, number, base, sha, required, *, approve_merge=False, method='squash',
             gqa_project=None, gqa_review_id=None, gqa_client=None):
    if not approve_merge: raise ValueError('Explicit --approve-merge required after human review of exact SHA')
    if method not in ('merge','squash','rebase'): raise ValueError('Unsupported merge method')
    if bool(gqa_project) != bool(gqa_review_id):
        raise ValueError('Provide both GQA project and review ID for the candidate gate')
    status=ci_status(api,number,base,sha,required)
    if not status['ci']['passed'] or status['draft'] is not False or status['mergeable'] is not True or status['mergeable_state']!='clean':
        status['reason']='CI, review/branch rules or mergeability not satisfied; resolve manually and recheck'; return status
    if gqa_project:
        from .qa.candidate import candidate_review
        status['gqa_candidate'] = candidate_review(api,number,base,sha,gqa_project,review_id=gqa_review_id,client=gqa_client)
        if status['gqa_candidate']['verdict'] != 'candidate_review_passed':
            status['reason']='GQA candidate source review gate blocked the merge'; return status
        if status['gqa_candidate']['base_sha'] != status['base_sha']:
            raise DeliveryError('Base changed between CI and GQA candidate review; recheck')

    # A rerun can change check results without changing the candidate SHA.
    status['ci'] = _ci(*api.checks(sha),sha,required)
    if not status['ci']['passed']:
        status['reason'] = 'CI no longer passes for this candidate; recheck before merging'
        return status

    pr=api.pr(number)
    if (_pr_identity(pr,api.repo,base)!=sha or pr.get('state')!='open' or pr.get('draft') is not False
            or pr.get('mergeable') is not True or pr.get('mergeable_state')!='clean'):
        raise DeliveryError('PR state changed before merge; recheck')
    if _pr_base_sha(pr) != status['base_sha']:
        raise DeliveryError('Base changed before merge; recheck')
    response=api.merge(number,sha,method)
    if not isinstance(response,dict) or response.get('merged') is not True:
        status['reason']='GitHub did not confirm a merge; inspect PR state'; return status
    status['merged']=True; status['merge_commit_sha']=_sha(response.get('sha')); return status
