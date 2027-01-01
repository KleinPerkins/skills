"""Protected placement: fixed GETs only, no provider calls or publication client."""
from datetime import datetime, timezone
from http.client import HTTPSConnection
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import skills_capture as C

E = C.E
CONFIG = '.github/skills-capture.json'
MAX_LOG = 2 * 1024 * 1024
API_HOST = 'api.github.com'


def api_headers():
    return {'Authorization': 'Bearer ' + os.environ['CI_READ_TOKEN'],
            'Accept': 'application/vnd.github+json', 'User-Agent': 'Skills-capture/1'}


def transport(method, path):
    C.need(method == 'GET' and (path == C.ROOT or path.startswith(C.ROOT + '/')), 'wrong endpoint')
    client = HTTPSConnection(API_HOST, timeout=8)
    try:
        client.request('GET', path, headers=api_headers())
        response = client.getresponse()
        return response.status, dict(response.getheaders()), response.read(C.LIMIT + 1)
    finally:
        client.close()

def original_job_log(job):
    """Follow only GitHub's single expiring log redirect, without forwarding its API credential."""
    client = HTTPSConnection(API_HOST, timeout=8)
    try:
        client.request('GET', f'{C.ROOT}/actions/jobs/{C.number(job)}/logs', headers=api_headers())
        response = client.getresponse()
        locations = [v for k, v in response.getheaders() if k.lower() == 'location']
        C.need(response.status == 302 and len(locations) == 1, 'original Actions job log unavailable')
    finally:
        client.close()
    location, = locations
    C.need(0 < len(location) <= 4096 and all(32 < ord(c) < 127 for c in location) and '\\' not in location,
           'unsafe Actions log redirect')
    url = urlsplit(location)
    C.need(url.scheme == 'https' and url.netloc == url.hostname and not url.fragment
           and url.path.startswith('/') and not url.path.startswith('//')
           and (url.hostname == 'results-receiver.actions.githubusercontent.com'
                or re.fullmatch(r'productionresults[a-z0-9]{1,20}\.blob\.core\.windows\.net', url.hostname or '')),
           'unsafe Actions log redirect')
    client = HTTPSConnection(url.hostname, timeout=8)
    try:
        target = url.path + ('?' + url.query if url.query else '')
        client.request('GET', target, headers={'Accept': 'text/plain', 'Accept-Encoding': 'identity'})
        response = client.getresponse()
        fields = [(k.lower(), v) for k, v in response.getheaders()]
        headers = dict(fields)
        sizes = [v for k, v in fields if k == 'content-length']
        C.need(response.status == 200 and not {'location', 'content-range', 'transfer-encoding'} & headers.keys()
               and headers.get('content-encoding', 'identity').lower() == 'identity'
               and headers.get('content-type', '').split(';', 1)[0].lower() in ('text/plain', 'application/octet-stream')
               and len(sizes) == 1 and re.fullmatch(r'[0-9]{1,7}', sizes[0]) and 0 < int(sizes[0]) <= MAX_LOG,
               'incomplete or unsupported Actions job log')
        length = int(sizes[0])
        data = bytearray()
        deadline = monotonic() + 12
        while len(data) < length:
            C.need(monotonic() <= deadline, 'Actions job log read deadline')
            chunk = response.read1(min(64 * 1024, length - len(data)))
            C.need(bool(chunk), 'partial Actions job log')
            data.extend(chunk)
        C.need(data.endswith(b'\n') and b'\0' not in data, 'partial Actions job log')
        return bytes(data)
    finally:
        client.close()


def git(*args):
    C.need(args[0] == '--no-replace-objects', 'require exact objects')
    return subprocess.run(['/usr/bin/git', *args], check=True, timeout=15, capture_output=True,
                          env={'PATH': '/usr/bin:/bin', 'GIT_CONFIG_NOSYSTEM': '1',
                               'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_NO_LAZY_FETCH': '1'}).stdout


def select(read, git, number, base, expected_profile):
    raw = C.scope.context(git, base, CONFIG).encode()
    C.need(E.digest(raw) == expected_profile, 'unapproved profile')
    selected = E.parse_json(raw)
    path = selected['path']
    workflow = C.scope.context(git, base, path).encode()
    spec = E.parse_json(workflow)
    original, = [s for s in spec['jobs']['stock']['steps'] if s.get('name') == 'Factory original']
    options = original['with']
    C.need(original['uses'] == 'Factory-AI/droid-action@' + C.stock.ACTION_SHA
           and selected['action'] == C.stock.ACTION_SHA
           and E.digest(workflow) == selected['workflow_sha256']
           and options['reasoning_effort'] in ('medium', 'high')
           and all((item['model'], item['effort']) == (options['review_model'], options['reasoning_effort'])
                   for item in selected['requested'])
           and options['fix_mode'] == 'off' and options['retry_mode'] == 'off'
           and all(options[k] == 'false' for k in ('auto_fix', 'review_incremental', 'upload_debug_artifacts',
                                                   'show_full_output', 'review_auto_resolve')),
           'workflow settings differ')
    workflow_id = read.get('/actions/workflows/' + path.split('/')[-1])['id']
    pr = read.get(f'/pulls/{C.number(number)}')
    head = pr['head']['sha']
    C.need(pr['head']['ref'] == selected['branch'] and pr['base']['sha'] == base, 'wrong controlled draft')
    for item in selected['material']:
        lines = C.stock.git_lines(C.scope.context(git, head, item['path']))
        item['source_line'] = lines[item['line'] - 1].strip()
    return dict(selected, workflow=C.number(workflow_id), base=base, head=head, pr=number, pr_node_id=pr['node_id'],
                workflow_ref=f'{C.REPO}/{path}@refs/heads/main')


def bounded(path, maximum):
    C.need(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= maximum, 'missing result')
    with path.open('rb') as file:
        raw = file.read(maximum + 1)
    C.need(len(raw) <= maximum, 'oversize result')
    return raw


def execute(mode, read, git, number, base, pin, run, now, *, event=None, pair=None, previous=None, observed=()):
    profile = select(read, git, number, base, pin)
    if mode in ('guard', 'recheck'):
        return C.intake(read, git, profile, event, run, now, previous, recheck=mode == 'recheck')
    C.need(mode in ('observe', 'settled') and (mode == 'observe') == (pair is not None), 'wrong phase')
    return C.collect(read, git, profile, run, now, previous=previous, raw_pair=pair, observed=observed)


def main():
    mode, *args = sys.argv[1:]
    env = os.environ
    if mode == 'settled':
        number, base, pin, run = args
        C.need(C.scope.OID.fullmatch(base) and E._hex(pin, 64)
               and git('--no-replace-objects', 'rev-parse', 'HEAD').strip().decode() == base,
               'independent read requires exact protected checkout and profile digest')
        now = datetime.now(timezone.utc).isoformat()
        result = execute(mode, C.Reads(transport, original_job_log), git, int(number), base, pin, int(run), now)
        from native_review_readback import evaluate
        policy = E.parse_json(C.scope.context(git, base, CONFIG).encode())['policy']
        decision = evaluate(git, **result['observations'], policy=policy, history=(), history_tip=E.GENESIS, now=now)
        print(E.canonical(dict(outcome=decision['outcome'], result_sha256=result['receipt'],
                               history_tip=decision['tip'], blockers=len(decision['open_blockers']),
                               runtime='unknown', automated_approval='held')).decode())
        sys.exit(0 if decision['outcome'] in ('pass', 'blocked') else 3)
    C.need(not args, 'unexpected workflow arguments')
    C.need(mode in ('guard', 'recheck', 'observe') and env['GITHUB_EVENT_NAME'] == C.EVENT
           and env['GITHUB_RUN_ATTEMPT'] == '1', 'ineligible action')
    event = E.parse_json(bounded(Path(env['GITHUB_EVENT_PATH']), C.LIMIT), max_bytes=C.LIMIT)
    pr = event['pull_request']
    base = pr['base']['sha']
    C.need(base == env['GITHUB_SHA'] == env['GITHUB_WORKFLOW_SHA']
           == git('--no-replace-objects', 'rev-parse', 'HEAD').strip().decode(), 'wrong protected checkout')
    # A one-draft capture has no protected predecessor reader. Hold successors, never infer a clean prefix.
    C.need(event['action'] == 'opened', 'reconcile predecessor before another capture')
    pair = None
    if mode == 'observe':
        folder = Path(env['RUNNER_TEMP']) / 'skills-stock'
        C.need(not folder.is_symlink(), 'unsafe results directory')
        pair = [bounded(folder / f'review_{name}.json', C.LIMIT) for name in ('candidates', 'validated')]
    pin = E.digest(bounded(Path(CONFIG), C.LIMIT))
    output = execute(mode, C.Reads(transport), git, event['number'], base, pin, int(env['GITHUB_RUN_ID']),
                     datetime.now(timezone.utc).isoformat(), event=event, pair=pair)
    if mode != 'recheck':
        print(output)
    if mode in ('recheck', 'observe'):
        boundary = C.LOG_START if mode == 'recheck' else C.LOG_END
        print(f"{boundary}{C.number(int(env['GITHUB_RUN_ID']))}/1")


if __name__ == '__main__':
    try:
        main()
    except Exception:
        sys.exit('Skills capture held. Reconcile original Actions checks and publication; do not rerun.')
