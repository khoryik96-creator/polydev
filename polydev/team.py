"""Deterministic specialist routing and fail-closed review aggregation."""
from __future__ import annotations
import json
import re
from pathlib import PurePosixPath

ROLES = {
    'security': ('Security engineer', 'Check authorization, secrets, unsafe inputs, dependency risks and abuse cases.'),
    'database': ('Database engineer', 'Check transactions, constraints, migrations, queries and data integrity.'),
    'backend': ('Backend engineer', 'Check API contracts, errors, concurrency, domain logic and service integration.'),
    'frontend': ('Frontend engineer', 'Check state, rendering, accessibility, browser behavior and API integration.'),
    'performance': ('Performance engineer', 'Check complexity, resource use, caching and scalability; never invent benchmarks.'),
    'devops': ('DevOps engineer', 'Check build, deployment configuration, reliability and observability; do not deploy.'),
    'qa': ('Principal QA engineer (local)', 'Check acceptance criteria, tests, edge cases and regressions. This is not GQA execution.'),
}
PATTERNS = {
    'security': r'\b(auth\w*|login|logout|password\w*|token\w*|secret\w*|permission\w*|security|session\w*|oauth|csrf|xss|injection|encrypt\w*|rbac|credential\w*|payments?)\b',
    'database': r'\b(database\w*|db|sql|postgres\w*|mysql|sqlite|mongo\w*|migration\w*|schema\w*|transaction\w*|orm|query|queries|prisma|redis|indexing)\b',
    'backend': r'\b(backend|api\w*|server\w*|endpoint\w*|service\w*|handler\w*|controller\w*|worker\w*|business logic|golang|python|graphql|grpc)\b',
    'frontend': r'\b(frontend|ui|ux|dashboard\w*|component\w*|react|vue|svelte|browser\w*|html|css|accessibility|form\w*|page\w*|layout\w*)\b',
    'performance': r'\b(performance|optim[iz]\w*|latency|throughput|slow|speed|scal\w*|concurren\w*|memory leak\w*|cache\w*|benchmark\w*|load test\w*)\b',
    'devops': r'\b(devops|deploy\w*|docker\w*|kubernetes|k8s|ci|cd|pipeline\w*|infrastructure|observability|monitor\w*|logging|terraform|nginx|helm|container\w*)\b',
}


def route(task: str, paths=(), previous=()) -> list[dict]:
    reasons = {r: set() for r in ROLES}
    reasons['qa'].add('mandatory acceptance and regression review')
    for entry in previous:
        if entry['role'] in reasons:
            reasons[entry['role']].update(entry['reasons'])
    for role, pattern in PATTERNS.items():
        if re.search(pattern, task, re.I):
            reasons[role].add('task keyword')
    for name in paths:
        path = PurePosixPath(name.lower())
        words = re.sub(r'[^a-z0-9]+', ' ', name.lower())
        for role, pattern in PATTERNS.items():
            if re.search(pattern, words):
                reasons[role].add('changed path: ' + name)
        if path.suffix in {'.go','.py','.java','.cs','.rs','.php','.rb','.kt','.cpp','.c'}:
            reasons['backend'].add('source extension: ' + path.suffix)
        if path.suffix in {'.tsx','.jsx','.html','.htm','.css','.scss','.vue','.svelte'}:
            reasons['frontend'].add('source extension: ' + path.suffix)
        if path.suffix in {'.ts','.js','.mjs','.cjs'}:
            reasons['frontend'].add('JavaScript/TypeScript source')
            reasons['backend'].add('JavaScript/TypeScript source')
        if path.suffix == '.sql':
            reasons['database'].add('SQL source')
        if '.github' in path.parts or path.name.startswith(('dockerfile','compose','docker-compose')) or path.suffix in {'.tf','.sh','.ps1'}:
            reasons['devops'].add('infrastructure path: ' + name)
    return [{'role':r,'title':ROLES[r][0],'reasons':sorted(reasons[r])[:12]} for r in ROLES if reasons[r]]


def plan_result(phase: dict) -> dict:
    try:
        obj = json.loads(phase['text'])
        if not phase['finished'] or phase.get('tool_errors') or not phase['read_paths'] or not isinstance(obj,dict) or set(obj) != {'steps','risks','acceptance'}:
            raise ValueError()
        for key, vals in obj.items():
            if not isinstance(vals,list) or len(vals)>20 or (key!='risks' and not vals) or any(not isinstance(x,str) or not x.strip() or len(x)>2000 for x in vals):
                raise ValueError()
        return {'status':'ready',**obj,'read_paths':phase['read_paths']}
    except (ValueError,KeyError,TypeError):
        return {'status':'inconclusive','reason':'Architect plan malformed, incomplete, or did not inspect source.'}


def aggregate(reviews: list[dict], selected: list[dict]) -> str:
    if not selected or [r.get('role') for r in reviews] != [s['role'] for s in selected]:
        return 'inconclusive'
    verdicts = [r.get('verdict') for r in reviews]
    if 'changes_required' in verdicts:
        return 'changes_required'
    return 'pass' if all(v=='pass' for v in verdicts) else 'inconclusive'
