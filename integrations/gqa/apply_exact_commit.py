#!/usr/bin/env python3
"""Opt-in patch for the inspected GQA code_review.go revision; no remote writes.

Default is dry run. Requires a clean Git worktree and exact upstream blob.
Run GQA Go tests and CI before merging the resulting change.
"""
import argparse
import difflib
import hashlib
import subprocess
from pathlib import Path

UPSTREAM_BLOB = '21fe28245b566c6abf7f481aeaa0623bea81956d'
TARGET = 'apps/api/code_review.go'


def transform(source):
    def replace(old,new):
        nonlocal source
        if source.count(old) != 1:
            raise ValueError('Expected upstream code pattern not found exactly once; do not force patch')
        source = source.replace(old,new,1)
    replace('  "path"\n','  "path"\n  "regexp"\n')
    replace('func selectReviewFiles(entries []treeEntry, focus string) ([]treeEntry, int) {','''func selectReviewFiles(entries []treeEntry, focus string) ([]treeEntry, int) {
  return selectReviewFilesAt(entries, focus, nil)
}

func selectReviewFilesAt(entries []treeEntry, focus string, required map[string]bool) ([]treeEntry, int) {''')
    replace('reviewablePath(e.Path, e.Size) && !isTestPath(e.Path)', 'reviewablePath(e.Path, e.Size) && (!isTestPath(e.Path) || required[e.Path])')
    replace('    pi, pj := reviewPriority(candidates[i].Path, focus), reviewPriority(candidates[j].Path, focus)', '''    if required[candidates[i].Path] != required[candidates[j].Path] {
      return required[candidates[i].Path]
    }
    pi, pj := reviewPriority(candidates[i].Path, focus), reviewPriority(candidates[j].Path, focus)''')
    replace('func fetchRepositorySources(ctx context.Context, repoURL, focus string) (repo, sha string, files []sourceFile, skipped int, err error) {','''var candidateCommitRE = regexp.MustCompile(`^[0-9a-f]{40}$`)

func fetchRepositorySources(ctx context.Context, repoURL, focus string) (repo, sha string, files []sourceFile, skipped int, err error) {
  return fetchRepositorySourcesAt(ctx, repoURL, focus, "", nil)
}

func fetchRepositorySourcesAt(ctx context.Context, repoURL, focus, requestedSHA string, required map[string]bool) (repo, sha string, files []sourceFile, skipped int, err error) {''')
    replace('  var info struct {\n    DefaultBranch string `json:"default_branch"`','''  treeSHA := ""
  if requestedSHA != "" {
    if !candidateCommitRE.MatchString(requestedSHA) {
      err = errors.New("invalid candidate commit SHA")
      return
    }
    var commit struct { SHA string `json:"sha"`; Commit struct { Tree struct { SHA string `json:"sha"` } `json:"tree"` } `json:"commit"` }
    if err = githubReadJSON(ctx, base+"/commits/"+requestedSHA, &commit); err != nil { return }
    if commit.SHA != requestedSHA || !candidateCommitRE.MatchString(commit.Commit.Tree.SHA) {
      err = errors.New("candidate commit or tree identity mismatch")
      return
    }
    sha = commit.SHA
    treeSHA = commit.Commit.Tree.SHA
  } else {
  var info struct {
    DefaultBranch string `json:"default_branch"`''')
    replace('  sha = branch.Commit.SHA\n  if len(sha) != 40 {','  sha = branch.Commit.SHA\n  }\n  if !candidateCommitRE.MatchString(sha) {')
    replace('  if err = githubReadJSON(ctx, base+"/git/trees/"+sha+"?recursive=1", &tree); err != nil {','  if treeSHA=="" { treeSHA=sha }\n  if err = githubReadJSON(ctx, base+"/git/trees/"+treeSHA+"?recursive=1", &tree); err != nil {')
    replace('  var tree struct {\n    Tree []struct {','  var tree struct {\n    Truncated bool `json:"truncated"`\n    Tree []struct {')
    replace('  entries := []treeEntry{}\n  for _, e := range tree.Tree {','''  if requestedSHA != "" && tree.Truncated {
    err = errors.New("candidate repository tree was truncated")
    return
  }
  entries := []treeEntry{}
  for _, e := range tree.Tree {''')
    replace('  selected, skipped := selectReviewFiles(entries, focus)','  selected, skipped := selectReviewFilesAt(entries, focus, required)')
    replace('    Focus string `json:"focus"`','    Focus string `json:"focus"`\n    CommitSHA string `json:"commit_sha"`\n    RequiredPaths []string `json:"required_paths"`')
    replace('    if err := json.NewDecoder(io.LimitReader(r.Body, 8<<10)).Decode(&body); err != nil {\n      fail(w, 400, "Invalid JSON body")\n      return\n    }','    if !parseJSON(w,r,&body) { return }')
    replace('  provider, ready := activeProvider(r.Context())','''  if body.CommitSHA != "" && !candidateCommitRE.MatchString(body.CommitSHA) {
    fail(w,400,"Expected exact lowercase commit SHA"); return
  }
  if len(body.RequiredPaths)>80 || (len(body.RequiredPaths)>0 && body.CommitSHA=="") {
    fail(w,400,"At most 80 required paths; exact commit required"); return
  }
  required := map[string]bool{}
  for _, p := range body.RequiredPaths {
    if p=="" || len(p)>1024 || path.Clean(p)!=p || strings.HasPrefix(p,"/") || p==".." || strings.HasPrefix(p,"../") || strings.Contains(p,"\\\\") || strings.ContainsRune(p,0) || required[p] {
      fail(w,400,"Invalid or duplicate required path"); return
    }
    required[p]=true
  }
  provider, ready := activeProvider(r.Context())''')
    replace('go s.executeCodeReview(reviewID, repoURL, body.Focus, provider)','go s.executeCodeReview(reviewID, repoURL, body.Focus, provider, body.CommitSHA, required)')
    replace('func (s *server) executeCodeReview(reviewID, repoURL, focus string, provider planningProvider) {','func (s *server) executeCodeReview(reviewID, repoURL, focus string, provider planningProvider, requestedSHA string, required map[string]bool) {')
    replace('fetchRepositorySources(ctx, repoURL, focus)\n  if err != nil {','fetchRepositorySourcesAt(ctx, repoURL, focus, requestedSHA, required)\n  if err != nil {')
    return source


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repo',type=Path)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    root=args.repo.resolve(strict=True)
    def git(*argv):
        return subprocess.check_output(['git',*argv],cwd=root,timeout=20).decode().strip()
    if Path(git('rev-parse','--show-toplevel')).resolve()!=root or git('status','--porcelain'):
        raise SystemExit('Use a clean GQA repository root on a dedicated branch')
    target=root/TARGET
    raw=target.read_bytes()
    # Git blob hash includes the object header; allow CRLF checkout only via Git canonical blob.
    canonical=subprocess.check_output(['git','show','HEAD:'+TARGET],cwd=root,timeout=20)
    blob=hashlib.sha1(b'blob '+str(len(canonical)).encode()+b'\0'+canonical).hexdigest()
    if blob!=UPSTREAM_BLOB or raw.replace(b'\r\n',b'\n')!=canonical:
        raise SystemExit('GQA source version mismatch. Review/rebase the patch manually; no files written.')
    original=canonical.decode('utf-8')
    updated=transform(original)
    # Parse/format with Go, but do not execute repository code in this patcher.
    updated=subprocess.run(['gofmt'],input=updated.encode(),capture_output=True,check=True,timeout=15).stdout.decode()
    if not args.apply:
        print(''.join(difflib.unified_diff(original.splitlines(True),updated.splitlines(True),fromfile=TARGET,tofile=TARGET)))
        print('Dry run only. Use --apply on a dedicated branch after review.')
        return
    target.write_bytes(updated.encode())
    print('Patched '+TARGET+'; run GQA Go tests and CI before using it.')

if __name__=='__main__': main()
