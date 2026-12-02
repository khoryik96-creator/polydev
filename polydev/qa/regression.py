"""Execute fixed check commands on trusted exact base/candidate commits.

Worktrees provide source separation, NOT a security sandbox. No dependency
installation or production requests are performed by this module. Test code
itself can execute arbitrary commands, so explicit trust is required.
"""
from pathlib import Path
from tempfile import TemporaryDirectory

from ..github import _git, _text, _sha
from ..workflow import _identity, _snapshot, _passed, _new_test
from ..workspace import Workspace, CHECKS, MAX_READ
from .gates import local_check_issue


def compare_checks(root, base_sha, sha, checks, *, allow_exec=False, regression_test=None):
    if not allow_exec:
        raise ValueError('Explicit --allow-exec required for trusted commits and tests')
    _sha(base_sha); _sha(sha)
    if base_sha==sha or not checks or len(checks)>8 or len(set(checks))!=len(checks) or any(c not in CHECKS for c in checks):
        raise ValueError('Use distinct commits and 1..8 distinct named checks')
    root=Path(root).expanduser().resolve(strict=True)
    if Path(_text(root,'rev-parse','--show-toplevel')).resolve()!=root or _git(root,'status','--porcelain=v1','-z','--untracked-files=all'):
        raise ValueError('Use a clean repository root')
    for commit in (base_sha,sha):
        if _text(root,'rev-parse',commit+'^{commit}')!=commit:
            raise ValueError('Commit identity mismatch')
    _git(root,'merge-base','--is-ancestor',base_sha,sha)
    if regression_test is not None:
        if not _new_test(regression_test) or not regression_test.endswith('.py') or checks != ['python-unittest']:
            raise ValueError('Identical regression test overlay supports a new Python unittest file and python-unittest only')
        if not regression_test.startswith('tests/') or not Path(regression_test).name.startswith('test_') or '..' in Path(regression_test).parts or '\\' in regression_test:
            raise ValueError('Use a new tests/test_*.py file (or nested equivalent)')
        # No replacement of any baseline path. Read only regular Git blob.
        old=_git(root,'--literal-pathspecs','ls-tree',base_sha,'--',regression_test)
        new=_git(root,'--literal-pathspecs','ls-tree',sha,'--',regression_test)
        if old or not new.startswith(b'100644 blob ') or new.count(b'\n')!=1:
            raise ValueError('Regression test must be a new regular nonexecutable file')
        overlay=_git(root,'show',sha+':'+regression_test)
        if not overlay or len(overlay)>MAX_READ:
            raise ValueError('Regression test is empty or too large')
    report={'base_sha':base_sha,'commit_sha':sha,'checks':checks,'same_test_overlay':regression_test,
            'release_approved':False,'sandboxed':False,'results':{},'verdict':'inconclusive'}
    with TemporaryDirectory(prefix='polydev-regression-') as folder:
        for label, commit in [('base',base_sha),('candidate',sha)]:
            path=Path(folder)/label
            _git(root,'worktree','add','--detach',str(path),commit,timeout=90)
            try:
                ws=Workspace(path,allow_exec=True)
                if regression_test is not None:
                    file=ws.resolve(regression_test,for_write=True)
                    if label=='base':
                        if file.exists(): raise ValueError('Regression overlay would overwrite a baseline file')
                        file.parent.mkdir(parents=True,exist_ok=True)
                    elif not file.is_file():
                        raise ValueError('Candidate test checkout is not a regular file')
                    # Normalize both disposable worktrees to the exact Git blob
                    # even when checkout converted the candidate to CRLF.
                    file.write_bytes(overlay)
                initial=_snapshot(ws.root); identity=_identity(ws.root)
                if regression_test is None:
                    results=[dict(ws.run_check(c),check=c) for c in checks]
                else:
                    # Run the identical selected test file, not two potentially different test suites.
                    test=Path(regression_test)
                    results=[dict(ws._command(['python','-m','unittest','discover','-s',str(test.parent),'-p',test.name]),executed=True,check='python-unittest')]
                if _identity(ws.root)!=identity or _snapshot(ws.root)!=initial:
                    raise ValueError('Test modified visible worktree or Git identity; evidence invalid')
                report['results'][label]=results
            finally:
                _git(root,'worktree','remove','--force',str(path),timeout=90)
    a,b=report['results']['base'],report['results']['candidate']
    issues = [
        {'revision': label, 'check': result['check'], 'reason': issue}
        for label, results in report['results'].items()
        for result in results
        if (issue := local_check_issue(result['check'], result)) is not None
    ]
    if issues:
        report['evidence_issues'] = issues
        return report
    if _passed(b) and not _passed(a):
        report['verdict']='base_failed_candidate_passed'
    elif _passed(a) and not _passed(b): report['verdict']='candidate_check_regression'
    elif _passed(a) and _passed(b): report['verdict']='both_passed'
    else: report['verdict']='both_failed'
    report['caveat']='Observed check outcomes only. Failure cause must be inspected; imports, dependencies and infrastructure may differ. Not GQA browser execution or release approval.'
    return report
