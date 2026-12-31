"""Capture-only Skills placement. The caller supplies protected selection, immutable Git, and a GET transport."""
import base64
from datetime import timedelta
import re

import native_review_publication as stock
import native_review_scope as scope
import review_evidence as E
from native_review_material import brief, material_request


REPO = 'KleinPerkins/skills'
RID, OWNER, ACTIONS = 1461925043, 49759187, 15368
ROOT = '/repos/' + REPO
EVENT = 'pull_request_target'
CLAIM, RESULT = 'skills-capture-assignment-v1', 'skills-capture-result-v1'
LIMIT = 512_000
LOG_START = 'Skills capture preflight complete:'
LOG_END = 'Skills capture observer complete:'
CLI_FALLBACK = re.compile(
    r"The requested model(?: [^\r\n]{1,300})? (?:is not allowed by your organization's model policy"
    r"|is not a recognized model id); retrying with the organization's default model")
PREFLIGHT_FALLBACK = re.compile(
    r'''Model "[^\r\n]{1,300}" is not allowed by the organization's model policy; '''
    r"omitting --model so droid exec uses the organization's default model")
need = scope.need


def digest(value):
    return E.digest(E.canonical(value))


def number(value):
    need(type(value) is int and 0 < value < 10**15, 'invalid GitHub ID')
    return value


def notice(title, value):
    data = base64.urlsafe_b64encode(E.canonical(value)).decode()
    need(title in (CLAIM, RESULT) and len(data) <= 3000, 'oversized notice')
    return f'::notice title={title}::{data}'


def decode(notes, title):
    row, = [n for n in notes if n.get('title') == title]
    need(row['annotation_level'] == 'notice' and len(row['message']) <= 3000, 'notice level or size')
    raw = base64.b64decode(row['message'], altchars=b'-_', validate=True)
    value = E.parse_json(raw)
    need(raw == E.canonical(value) and base64.urlsafe_b64encode(raw).decode() == row['message'],
         'noncanonical capture')
    return value


class Reads:
    """No URL/method from the record. A second page or redirect is a hold, not truncated evidence."""
    def __init__(self, transport, logs=None):
        self.transport = transport
        self.logs = logs
        self.remaining = 96

    def get(self, suffix):
        self.remaining -= 1
        need(self.remaining >= 0 and (not suffix or re.fullmatch(r'/[a-zA-Z0-9./?_=+-]*', suffix)) and '..' not in suffix,
             'out-of-bounds read')
        status, headers, body = self.transport('GET', ROOT + suffix)
        need(status == 200 and not any(k.lower() in ('link', 'location') for k in headers),
             'incomplete or redirected GitHub read')
        return E.parse_json(body, max_bytes=LIMIT)

    def page(self, path, key=None):
        obj = self.get(path + '?per_page=100')
        rows = obj[key] if key else obj
        need(type(rows) is list and len(rows) < 100 and
             (not key or type(obj['total_count']) is int and obj['total_count'] == len(rows)), 'page not complete')
        return rows

    def notes(self, job, attempt):
        api = 'https://api.github.com' + ROOT
        check = job['check_run_url'].removeprefix(api + '/check-runs/')
        need(check.isdecimal() and int(check) > 0, 'check URL')
        row = self.get('/check-runs/' + check)
        need(row['id'] == int(check) and row['app']['id'] == ACTIONS
             and row['check_suite']['id'] == attempt['check_suite_id'] and row['name'] == job['name']
             and row['head_sha'] == attempt['head_sha'] and row['status'] == 'completed'
             and row['conclusion'] == 'success', 'wrong Actions check')
        notes = self.page('/check-runs/' + check + '/annotations')
        need(row['output']['annotations_count'] == len(notes), 'missing annotations')
        for item in notes:
            text = (item.get('title', '') or '') + ' ' + (item.get('message', '') or '')
            need(item.get('annotation_level') != 'failure' and
                 not re.search(r'fallback|not allowed by|omitting --model|default model|downgrad|invalid config',
                               text, re.I), 'fallback or configuration failure')
        return notes

    def fallback_scan(self, job, run):
        self.remaining -= 2
        need(self.remaining >= 0 and self.logs is not None, 'original Actions job log unavailable')
        text = self.logs(number(job)).decode('utf-8')
        need(not PREFLIGHT_FALLBACK.search(text), 'observed Factory preflight fallback')
        need(not CLI_FALLBACK.search(text), 'observed Factory CLI fallback')
        bounds = []
        for label in (LOG_START, LOG_END):
            line = re.escape(f'{label}{number(run)}/1')
            rows = list(re.finditer(r'^(?:\d{4}-\d\d-\d\dT[0-9:.]+Z )?' + line + r'\r?$', text, re.M))
            need(len(rows) == 1, 'incomplete original Actions job log')
            bounds.append(rows[0].start())
        need(bounds[0] < bounds[1], 'incomplete original Actions job log')

def target(read, profile):
    n = number(profile['pr'])
    repo, main, pr = read.get(''), read.get('/branches/main'), read.get(f'/pulls/{n}')
    need(repo['full_name'] == REPO and repo['id'] == RID and repo['owner']['id'] == OWNER
         and pr['number'] == n and pr['node_id'] == profile['pr_node_id'] and pr['user']['id'] == OWNER
         and pr['state'] == 'open' and not pr['merged'] and pr['draft'] is True
         and pr['base']['repo']['id'] == pr['head']['repo']['id'] == RID
         and main['protected'] and pr['base']['ref'] == main['name'] == 'main'
         and main['commit']['sha'] == pr['base']['sha'] == profile['base'], 'wrong current PR/main')
    repo = dict(full_name=REPO, id=RID, owner=dict(id=OWNER))
    main = dict(name='main', protected=True, commit=dict(sha=profile['base']))
    stable = {key: pr[key] for key in ('number', 'node_id', 'title', 'body', 'changed_files', 'state', 'merged', 'draft')}
    return dict(repository=repo, main=main, pr=dict(stable, user=dict(id=OWNER),
                head=dict(sha=pr['head']['sha'], repo=dict(id=RID)),
                base=dict(sha=profile['base'], ref='main', repo=dict(id=RID))))


def workflow_run(read, profile, run, phase):
    wid = number(profile['workflow'])
    meta = read.get(f'/actions/workflows/{wid}')
    path = profile['path']
    need(meta['id'] == wid and meta['state'] == 'active' and meta['path'] == path, 'workflow drift')
    prefix = f'/actions/runs/{number(run)}'
    attempt = read.get(prefix + '/attempts/1')
    live = read.get(prefix)
    for row in (attempt, live):
        need(row['id'] == run and row['workflow_id'] == wid and row['path'] == path and row['event'] == EVENT
             and row['repository']['id'] == RID and row['actor']['id'] == row['triggering_actor']['id'] == OWNER
             and row['head_sha'] == profile['base'] and row['run_attempt'] == 1
             and row['display_title'] == f"skills-review:{profile['pr']}:{profile['head']}"
             and row['check_suite_id'] == number(attempt['check_suite_id'])
             and row['status'] == ('completed' if phase == 'settled' else 'in_progress')
             and row['conclusion'] == ('success' if phase == 'settled' else None), 'attempt not current')
    jobs = read.page(prefix + '/attempts/1/jobs', 'jobs')
    roles = {job['name']: job for job in jobs}
    required = {'Capture guard'} if phase == 'guard' else {'Capture guard', 'Factory publish'}
    optional = {'Factory publish'} if phase == 'guard' else set()
    need(len(roles) == len(jobs) and required <= roles.keys() <= required | optional
         and len({number(job['id']) for job in jobs}) == len(jobs), 'ambiguous job topology')
    for job in jobs:
        if phase == 'guard' and job['name'] in optional:
            need(job['run_id'] == run and job['run_attempt'] == 1 and job['head_sha'] == profile['base']
                 and job['status'] == 'queued' and job['conclusion'] is None, 'unexpected provider start')
            continue
        running = phase == 'guard' or (phase != 'settled' and job['name'] == 'Factory publish')
        need(job['run_id'] == run and job['run_attempt'] == 1 and job['head_sha'] == profile['base']
             and job['status'] == ('in_progress' if running else 'completed')
             and job['conclusion'] == (None if running else 'success'), 'wrong job')
    return attempt, roles


def prior_attempts(read, profile, run, head):
    rows = read.page(f"/actions/workflows/{number(profile['workflow'])}/runs", 'workflow_runs')
    need(len({number(r['id']) for r in rows}) == len(rows) and any(r['id'] == run for r in rows),
         'incomplete attempt history')
    for row in rows:
        label = re.fullmatch(r'skills-review:([1-9][0-9]*):([a-f0-9]{40})', row['display_title'])
        need(row['event'] == EVENT and label and row['workflow_id'] == profile['workflow'],
             'ambiguous predecessor; reconcile')
        if row['id'] == run:
            need((int(label[1]), label[2]) == (profile['pr'], head), 'run history drift')
            continue
        if int(label[1]) != profile['pr']:
            continue
        need(label[2] != head, 'revision already attempted')
        need(False, 'earlier result not reconciled')


def result_counts(pair, fresh, retained):
    need(type(pair) is dict and pair.keys() == {'candidates', 'validator', 'count', 'approved', 'fresh'}
         and all(type(pair[k]) is int for k in ('count', 'approved', 'fresh'))
         and pair['fresh'] == len(fresh)
         and 0 <= pair['fresh'] <= pair['approved'] <= min(pair['count'], pair['fresh'] + len(retained))
         and pair['count'] <= E.MAX_REPORT_ROWS, 'published count differs')


def snapshot(read, git, profile, run, phase, previous=None):
    # This one-draft collector has no protected reader for predecessor evidence.
    need(previous is None, 'reconcile predecessor before another capture')
    t = target(read, profile)
    pr = t['pr']
    base, head = profile['base'], pr['head']['sha']
    attempt, roles = workflow_run(read, profile, run, phase)
    need(head == profile['head'] and head != base, 'head changed')
    prior_attempts(read, profile, run, head)
    plan = scope.discover(git, base, head)
    rows = [item['path'] for item in plan['paths']]
    need(rows == profile['inventory'] and pr['changed_files'] == len(rows), 'missing or changed inventory')
    material, requested = profile['material'], profile['requested']
    material_request(material)
    brief(pr['body'], material)
    policy = profile['policy']
    allowed, independent = E._policy(policy)
    E._settings(dict(requested=requested, observed=[]), policy, allowed, independent)
    workflow = scope.context(git, base, profile['path']).encode()
    guideline = scope.context(git, base, '.factory/skills/review-guidelines/SKILL.md').encode()
    need(E.digest(workflow) == profile['workflow_sha256'] and E.digest(guideline) == profile['rubric_sha256']
         and (pr['title'], pr['body']) == (profile['title'], profile['brief']), 'protected selection differs')
    for item in material:
        at = head if item['at'] == 'head' else plan['merge_base_sha']
        lines = stock.git_lines(scope.context(git, at, item['path']))
        need(item['line'] <= len(lines) and lines[item['line'] - 1].strip() == item['source_line'],
             'selected source changed')
    need(profile['action'] == stock.ACTION_SHA and profile['provider'] == 'factory'
         and profile['workflow_ref'] == f"{REPO}/{profile['path']}@refs/heads/main"
         and E.digest(plan['trusted_instructions'].encode()) == profile['instructions_sha256']
         and profile['publisher'] == 138933559 and not independent
         and profile['fallback'] == 'hold-automation'
         and profile['policy']['required_passes'] == ['candidates', 'validator'], 'configuration error')
    binding = dict(repository=REPO, repository_id=RID, pr=pr['number'], pr_node_id=pr['node_id'],
                   head_sha=head, base_sha=base, provider='factory', workflow_sha=base,
                   run_id=run, run_attempt=1, attempt_id=f'factory-{run}-1',
                   workflow_ref=profile['workflow_ref'], policy_sha256=digest(policy), inventory_sha256=digest(rows),
                   instructions_sha256=profile['instructions_sha256'], rubric_sha256=profile['rubric_sha256'])
    E._binding(binding)
    assignment = digest([binding, profile, pr['title'], pr['body'], plan['merge_base_sha'], plan['diff_sha256'],
                         None])
    return t, plan, binding, attempt, roles, assignment


def selected_row(row, fields):
    selected = {k: row[k] for k in fields.split() if k in row}
    if 'user' in row:
        selected['user'] = {k: row['user'][k] for k in ('id', 'type')}
    return selected


def published(read, profile, *, before=False):
    n, bot = profile['pr'], profile['publisher']
    comments = read.page(f'/issues/{n}/comments')
    summaries = [selected_row(r, 'id body issue_url html_url created_at updated_at')
                 for r in comments if stock.exact_actor(r, bot) and stock.SUMMARY in r['body']]
    reviews = read.page(f'/pulls/{n}/reviews')
    inline = read.page(f'/pulls/{n}/comments')
    for group in (comments, reviews, inline):
        stock.index(group)
    for rows in (reviews, inline):
        for row in (r for r in rows if stock.exact_actor(r, bot)):
            origin = row.get('original_commit_id', row['commit_id'])
            need(not before and origin == row['commit_id'] == profile['head']
                 and not row.get('in_reply_to_id'), 'unaccounted author publication')
    if before:
        need(not summaries, 'unreconciled mutable publication')
        return
    summary, = summaries
    files = read.page(f'/pulls/{n}/files')
    def selected(rows, fields):
        return sorted([selected_row(r, 'id body html_url commit_id ' + fields) for r in rows
                       if stock.exact_actor(r, bot) and r.get('original_commit_id', r['commit_id']) == profile['head']],
                      key=lambda r: r['id'])
    parents = selected(reviews, 'state submitted_at')
    comments = selected(inline, 'side line original_line path pull_request_review_id pull_request_url created_at '
                       'updated_at original_commit_id start_line start_side original_start_line')
    files = [selected_row(r, 'filename status additions deletions changes patch sha previous_filename') for r in files]
    return summary, parents, comments, sorted(files, key=lambda r: r['filename'])


def intake(read, git, profile, event, run, now, previous=None, *, recheck=False):
    stage = 'recheck' if recheck else 'guard'
    t, plan, b, attempt, jobs, frozen = snapshot(read, git, profile, run, stage, previous)
    pr = event['pull_request']
    need(event['action'] == 'opened' and event['repository']['id'] == RID
         and event['sender']['id'] == OWNER and pr['number'] == b['pr'] and pr['node_id'] == b['pr_node_id']
         and pr['user']['id'] == OWNER and pr['draft'] is True and pr['state'] == 'open'
         and pr['head']['repo']['id'] == pr['base']['repo']['id'] == RID and pr['base']['ref'] == 'main'
         and pr['head']['sha'] == b['head_sha'] and pr['base']['sha'] == b['base_sha']
         and pr['title'] == t['pr']['title'] and pr['body'] == t['pr']['body'], 'event drift')
    published(read, profile, before=True)
    if recheck:
        claim = decode(read.notes(jobs['Capture guard'], attempt), CLAIM)
        need(claim['assignment'] == frozen and E._time(claim['at']) <= E._time(now), 'claim drift')
        return b
    return notice(CLAIM, dict(assignment=frozen, at=now))


def collect(read, git, profile, run, now, *, previous=None, raw_pair=None, observed=()):
    phase = 'settled' if raw_pair is None else 'observe'
    t, plan, b, attempt, jobs, frozen = snapshot(read, git, profile, run, phase, previous)
    claim = decode(read.notes(jobs['Capture guard'], attempt), CLAIM)
    job = jobs['Factory publish']
    step, = [r for r in job['steps'] if r['name'] == 'Factory original']
    need(step['status'] == 'completed' and step['conclusion'] == 'success' and claim['assignment'] == frozen,
         'failed step or changed assignment')
    start, end = step['started_at'], step['completed_at']
    need(E._time(attempt['created_at']) <= E._time(claim['at']) <= E._time(start) <= E._time(end)
         <= E._time(now) <= E._time(start) + timedelta(seconds=profile['policy']['max_age_seconds']), 'stale review')
    views = published(read, profile)
    summary, reviews, inline, files = views
    lines = stock.stock_terminal(summary, b)
    state = stock.marker(lines[1], 'droid-review-state:v1')
    need(state['head'] == b['head_sha'] and state['base'] == b['base_sha'] and state['reviewed'][-1:] == [b['head_sha']]
         and lines[0] == stock.SUMMARY and E._time(start) <= E._time(summary['updated_at']) <= E._time(end),
         'stock publication does not belong to this execution')
    threads = dict(binding=b, reviews=[r['id'] for r in reviews], inline=[r['id'] for r in inline], prior=[])
    final = stock.publication_digest(*views, threads, None)
    identity = dict(assignment=frozen, run=run, attempt=1, job=job['id'], publication=final)
    fresh, retained, resolved = stock.observable_transitions(state, b, None)
    need(not retained and not resolved, 'unexpected prior finding in original capture')
    if raw_pair is not None:
        pair = stock.observable_pass_pair(raw_pair, b, lines[3], profile['material'], max_bytes=LIMIT,
                                          fresh=fresh, retained=retained)
    else:
        result = decode(read.notes(job, attempt), RESULT)
        pair = result.pop('pair')
        need(result == identity, 'retained result differs')
        need(E._time(job['completed_at']) >= E._time(end) and E._time(job['completed_at']) <= E._time(now),
             'terminal chronology')
        read.fallback_scan(job['id'], run)
    result_counts(pair, fresh, retained)
    stock.observable_inline(fresh, reviews, inline, b, profile['publisher'])
    policy = profile['policy']
    E._settings(dict(requested=profile['requested'], observed=list(observed)), policy, *E._policy(policy))
    receipt = dict(binding=b, job_id=job['id'], action_sha=stock.ACTION_SHA)
    for phase in ('candidates', 'validator'):
        receipt[phase] = dict(version=1, repository=REPO, pr=b['pr'], head_sha=b['head_sha'], base_ref='main',
                              count=pair['count'], at=pair[phase])
    receipt['validator']['skipped'] = 0
    need(stock.completed_passes(receipt, b, job['id'], E._time(start), E._time(summary['updated_at'])),
         'pass chronology')
    if raw_pair is not None:
        return notice(RESULT, dict(identity, pair=pair))
    producer = dict(action_sha=stock.ACTION_SHA, binding=b, publisher_id=profile['publisher'],
                    started_at=start, completed_at=job['completed_at'], stock_job_id=job['id'],
                    pass_completion=receipt, diff_sha256=plan['diff_sha256'], merge_base_sha=plan['merge_base_sha'],
                    coverage_format='public-citations/v1', threads=threads, observed=list(observed),
                    fallback_scan=stock.OBSERVABLE_FALLBACK_SCAN,
                    terminal=dict(binding=b, status=attempt['status'], conclusion=attempt['conclusion'],
                                  completed_at=job['completed_at']),
                    publication_final=dict(binding=b, status='final', observation_sha256=final),
                    configured_scope_sha256=digest([t['pr']['body'], profile['material'], profile['requested']]))
    observations = dict(binding=b, producer=producer, summary=summary, reviews=reviews, inline=inline, files=files,
                        material=profile['material'], requested=profile['requested'], brief_text=t['pr']['body'])
    need(target(read, profile) == t and published(read, profile) == views, 'collection changed on reread')
    settled, confirmed = workflow_run(read, profile, run, 'settled')
    need(settled['check_suite_id'] == attempt['check_suite_id'] and confirmed == jobs, 'completion drift')
    return dict(target=t, observations=observations, attempt=attempt, stock=job, receipt=digest(identity),
                summary=summary, head=b['head_sha'], run=run)
