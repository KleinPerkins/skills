import json
import subprocess
import os
import socket
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import review_runner as runner
import review_broker as broker
import review_followups as followups

contract = runner.contract


def target():
    return {'repository': 'KleinPerkins/skills', 'repository_id': 1461925043, 'pr': 2, 'pr_node_id': 'PR_2',
            'head_sha': 'a' * 40, 'base_sha': 'b' * 40, 'merge_base_sha': 'c' * 40,
            'diff_sha256': 'd' * 64, 'policy_sha256': 'e' * 64}


def finding(severity):
    return {'id': 'empty-input', 'path': 'calc.py', 'line': 2, 'severity': severity,
            'title': 'Handle empty input', 'trigger': 'Call calc with an empty list',
            'observed': 'The example prints an unexpected hint',
            'expected': 'The example prints the documented message',
            'consequence': 'The example is confusing', 'acceptance': 'Run the empty-input test'}


def action():
    return {'id': 'empty-input', 'title': 'Print the correct message for empty input',
            'remaining_gap': 'calc([]) prints the nonempty-input hint',
            'proposed_change': 'Print the documented message when the list is empty',
            'acceptance': 'Call calc([]) and assert stdout is the documented empty-input message'}


def report(severity=None, coverage='complete', resolutions=None):
    return {'coverage': coverage, 'summary': 'Inspected the patch',
            'findings': [finding(severity)] if severity else [], 'resolutions': resolutions or []}


def record(value, current=None):
    return {'schema': contract.SCHEMA, 'id': '1' * 32, 'tuple': current or target(), 'route': 'test',
            'started_at': contract.utc(), 'completed_at': contract.utc(), 'capture_sha256': 'b' * 64,
            'rubric_sha256': contract.digest(contract.RUBRIC.encode()), 'report': value,
            'p3': contract.pending_p3([], value)}


def comment(value, identity):
    stamp = contract.utc()
    return {'id': identity, 'created_at': stamp, 'updated_at': stamp,
            'user': {'id': runner.creation.OWNER_ID, 'type': 'User'},
            'body': contract.MARKER + contract.canonical(value).decode()}


class ReviewContractTests(unittest.TestCase):
    def test_only_signed_review_enters_protected_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / 'runner'
            subprocess.run([contract.SSH_KEYGEN, '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True)
            keys = contract.review_keys({'portable_review_signers': {
                'canary': ' '.join(key.with_suffix('.pub').read_text().split()[:2])}})
            current = target()
            review = record(report('P3'), current)
            review['p3_actions'] = [action()]
            signed = contract.sign_record(review, 'canary', key, 1)
            verified = comment(signed, 1)
            now = datetime.now(timezone.utc)
            result, _ = contract.choose_record([verified], current, now, runner.creation.OWNER_ID, keys=keys)
            self.assertEqual(result, review)
            for invalid in (comment(review, 1), comment(signed, 2),
                            comment(dict(signed, record=dict(review, p3_actions=[])), 1),
                            comment(dict(signed, record=dict(review, route='other')), 1)):
                with self.assertRaises(contract.Invalid):
                    contract.choose_record([invalid], current, now, runner.creation.OWNER_ID, keys=keys)
            with self.assertRaises(contract.Invalid):
                contract.choose_record([verified], dict(current, head_sha='f' * 40), now,
                                       runner.creation.OWNER_ID, keys=keys)

    def test_signed_history_uses_only_protected_refs(self):
        api = Mock()
        policy = {'portable_review_signers': {'canary': 'ssh-ed25519 ' + 'A' * 68},
                  'portable_review_tag_writer': 23, 'portable_review_tag_ruleset': 24,
                  'portable_review_tag_ruleset_revision': '2026-12-05T08:00:00Z'}
        rules = {'id': 24, 'target': 'tag', 'enforcement': 'active', 'updated_at': '2026-12-05T08:00:00Z',
                 'conditions': {'ref_name': {'include': ['refs/tags/dev-review/*/*'], 'exclude': []}},
                 'bypass_actors': [{'actor_id': 23, 'actor_type': 'Integration', 'bypass_mode': 'always'}],
                 'rules': [{'type': name} for name in ('creation', 'update', 'deletion')]}
        api.call.side_effect = [rules, []]
        self.assertEqual(runner.review_records(api, '/repos/KleinPerkins/skills', 2, policy), [])
        self.assertEqual([args.args[1] for args in api.call.call_args_list],
                         ['/repos/KleinPerkins/skills/rulesets/24',
                          '/repos/KleinPerkins/skills/git/matching-refs/tags/dev-review/2/'])
        redacted = {key: value for key, value in rules.items() if key != 'bypass_actors'}
        api.call.side_effect = [redacted, []]
        self.assertEqual(runner.review_records(api, '/repos/KleinPerkins/skills', 2, policy), [])
        policy['portable_review_tag_ruleset_revision'] = '2026-12-05T09:23:48.478-08:00'
        api.call.side_effect = [dict(redacted, updated_at='2026-12-05T17:23:48.478Z'), []]
        self.assertEqual(runner.review_records(api, '/repos/KleinPerkins/skills', 2, policy), [])
        for changed in (dict(rules, bypass_actors=[], updated_at='2026-12-05T17:23:48.478Z'),
                        dict(redacted, updated_at='2026-12-05T17:23:48.479Z')):
            api.call.side_effect = [changed]
            with self.assertRaisesRegex(contract.Invalid, 'protections'):
                runner.review_records(api, '/repos/KleinPerkins/skills', 2, policy)

    def test_broker_rejects_caller_selected_review_bytes(self):
        client, server = socket.socketpair()
        with tempfile.TemporaryDirectory() as tmp, client, server:
            client.sendall(b'{"pr":2,"routes":[],"report":{"coverage":"complete"}}\n')
            service = Mock(author_uid=os.getuid(), state=Path(tmp), routes=[])
            with patch.object(broker, 'review') as invoke:
                broker.Request(server, None, service)
            self.assertEqual(client.recv(128), b'"unavailable"\n')
            invoke.assert_not_called()

    def test_broker_installation_writes_are_limited_to_review_refs(self):
        installation = broker.Installation('KleinPerkins/skills', 42, 73, None)
        with patch.object(installation, 'installation_token') as token:
            for verb, path in (('POST', '/repos/KleinPerkins/skills/pulls'),
                               ('PATCH', '/repos/KleinPerkins/skills/git/refs/tags/dev-review/2/1'),
                               ('GET', '/repos/KleinPerkins/other')):
                with self.assertRaises(ValueError):
                    installation.call(verb, path)
        token.assert_not_called()

    def test_signed_broker_requires_distinct_local_model_peer(self):
        for route in ({'kind': 'local'}, {'kind': 'local-socket', 'service_uid': 502}):
            with self.assertRaises(ValueError):
                broker.protected_route(route, author_uid=502)
        route = {'kind': 'local-socket', 'service_uid': 503}
        self.assertEqual(broker.protected_route(route, author_uid=502), route)

    def test_local_model_peer_checked_before_request_bytes(self):
        connection = Mock()
        connection.__enter__ = Mock(return_value=connection)
        connection.__exit__ = Mock(return_value=False)
        with patch.object(runner.socket, 'socket', return_value=connection), \
             patch.object(runner, 'peer_uid', return_value=502), \
             patch.object(runner.http.client, 'HTTPConnection') as http:
            with self.assertRaisesRegex(contract.Invalid, 'identity differs'):
                runner.local_socket_response({'socket': '/tmp/reviewer.sock', 'service_uid': 503,
                                              'timeout': 5}, b'review packet', Mock())
        http.assert_not_called()

    def test_shared_calibration(self):
        for scenario, data, expected in [
            ('clean', report(), 'pass'), ('style only', report(), 'pass'),
            ('minor', report('P3'), 'pass'), ('material', report('P2'), 'fail'),
            ('critical', report('P0'), 'fail'), ('high', report('P1'), 'fail'),
            ('missing context', report(coverage='incomplete'), 'incomplete')]:
            with self.subTest(scenario=scenario):
                self.assertEqual(contract.verdict(contract.validate_report(data)), expected)

    def test_p3_queue_survives_and_can_be_resolved_without_blocking(self):
        first = record(report('P3'))
        second = record(report(), dict(target(), head_sha='9' * 40))
        second['p3'] = first['p3']
        now = datetime.now(timezone.utc)
        chosen, _ = contract.choose_record([comment(first, 1), comment(second, 2)],
                                           second['tuple'], now, runner.creation.OWNER_ID)
        self.assertEqual(chosen['p3'], first['p3'])
        second['report']['resolutions'] = [{'id': 'empty-input', 'evidence': 'The example now matches the guide.'}]
        second['p3'] = []
        chosen, _ = contract.choose_record([comment(first, 1), comment(second, 2)],
                                           second['tuple'], now, runner.creation.OWNER_ID)
        self.assertEqual(chosen['p3'], [])

    def test_finding_must_stand_alone(self):
        data = report('P3')
        data['findings'][0]['acceptance'] = ''
        with self.assertRaises(contract.Invalid):
            contract.validate_report(data)

    def test_p3_actions_must_be_well_formed_and_match_the_signed_queue(self):
        value = record(report('P3'))
        now = datetime.now(timezone.utc)
        self.assertEqual(contract.validate_record(value, target(), now), value)
        confirmed = dict(value, p3_actions=[action()])
        self.assertEqual(contract.validate_record(confirmed, target(), now), confirmed)
        for actions in ([dict(action(), id='not-in-the-queue')], [action(), action()],
                        [dict(action(), proposed_change=' ')], [{'id': 'empty-input'}]):
            with self.subTest(actions=actions), self.assertRaises(contract.Invalid):
                contract.validate_record(dict(value, p3_actions=actions), target(), now)

    def test_blockers_survive_switching_reviewers_and_revisions(self):
        first = record(report('P2'))
        current = dict(target(), head_sha='f' * 40)
        clear = record(report(), current)
        now = datetime.now(timezone.utc)
        with self.assertRaisesRegex(contract.Invalid, 'earlier blocking'):
            contract.choose_record([comment(first, 1), comment(clear, 2)], current, now,
                                   runner.creation.OWNER_ID)
        clear['report']['resolutions'] = [{'id': 'empty-input', 'evidence': 'The new branch handles empty input.'}]
        chosen, blockers = contract.choose_record([comment(first, 1), comment(clear, 2)], current,
                                                   datetime.now(timezone.utc), runner.creation.OWNER_ID)
        self.assertEqual(chosen, clear)
        self.assertEqual(blockers, [])

    def test_rejects_stale_and_untrusted_records(self):
        entry = comment(record(report('P3')), 5)
        with self.assertRaises(contract.Invalid):
            contract.choose_record([entry], dict(target(), base_sha='9' * 40),
                                   datetime.now(timezone.utc), runner.creation.OWNER_ID)
        entry['user']['id'] = 0
        with self.assertRaises(contract.Invalid):
            contract.choose_record([entry], target(), datetime.now(timezone.utc), runner.creation.OWNER_ID)


class ReviewRunnerTests(unittest.TestCase):
    def test_p3_assessment_submits_exact_packet_and_omits_unconfirmed_findings(self):
        packet = {'tuple': target(), 'untrusted_candidate_diff': 'exact change'}
        proposals = [finding('P3'), dict(finding('P3'), id='already-works',
                     observed='The existing test passes', expected='The test should pass')]
        route = {'kind': 'local-socket', 'timeout': 600}
        progress = Mock()
        with patch.object(runner, 'invoke', return_value=({'actions': [action()]}, b'')) as invoke:
            self.assertEqual(runner.assess_p3(route, packet, proposals, progress), [action()])
            self.assertEqual(invoke.call_args.args[:3], (dict(route, timeout=180),
                             dict(packet, p3_proposals=proposals), runner.P3_TRIAGE))
            self.assertIs(invoke.call_args.kwargs['schema'], contract.P3_ACTION_SCHEMA)
        for response in ({'actions': []}, {'actions': [dict(action(), id='unreviewed')]},
                         {'actions': [action(), action()]}, {'actions': [dict(action(), acceptance='')]}):
            with self.subTest(response=response), patch.object(runner, 'invoke', return_value=(response, b'')):
                self.assertEqual(runner.assess_p3(route, packet, proposals, progress), [])
        with patch.object(runner, 'invoke', side_effect=OSError('provider body')):
            self.assertEqual(runner.assess_p3(route, packet, proposals, progress), [])
        progress.assert_called_with('p3_assessment_unavailable', reason='OSError')

    def test_malformed_provider_message_cannot_abort_passing_review(self):
        packet = {'tuple': target(), 'untrusted_candidate_diff': 'exact change'}
        route = {'kind': 'local-socket', 'model': 'fixture', 'timeout': 30}
        progress = Mock()
        for choice in (None, {'finish_reason': 'stop', 'message': None}):
            with self.subTest(choice=choice), patch.object(
                    runner, 'local_socket_response', return_value=contract.canonical({'choices': [choice]})):
                self.assertEqual(runner.assess_p3(route, packet, [finding('P3')], progress), [])
                progress.assert_called_with('p3_assessment_unavailable', reason='Invalid')

    def test_freeze_reads_policy_from_base(self):
        base_enrollment = json.loads((SCRIPTS.parent / '.github' / 'review-enrollments.json').read_bytes())
        policy = json.dumps(dict(base_enrollment, portable_review='v2')).encode()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()

            def git(*args):
                return subprocess.check_output(
                    ['/usr/bin/git', '-C', str(root), '-c', 'core.hooksPath=/dev/null',
                     '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', *args]
                ).decode().strip()

            git('init', '-q', '--template=')
            git('remote', 'add', 'origin', 'https://github.com/' + runner.creation.REPOSITORY + '.git')
            (root / '.github').mkdir()
            (root / '.github' / 'review-enrollments.json').write_bytes(policy)
            (root / 'AGENTS.md').write_text('Review the synthetic fixture.\n')
            (root / 'fixture.txt').write_text('before\n')
            git('add', '-A')
            git('commit', '-qm', 'Base')
            base = git('rev-parse', 'HEAD')
            (root / 'fixture.txt').write_text('after\n')
            git('commit', '-qam', 'Candidate')
            head = git('rev-parse', 'HEAD')

            packet = runner.freeze(root, runner.creation.REPOSITORY,
                                   {'head': {'sha': head}, 'number': 2, 'node_id': 'PR_2'}, base, [])
            self.assertEqual(packet['tuple']['policy_sha256'], contract.digest(policy))
            self.assertEqual(packet['tuple']['head_sha'], head)
            self.assertEqual(packet['tuple']['base_sha'], base)
            self.assertIn('+after', packet['untrusted_candidate_diff'])
            self.assertEqual(packet['trusted_policy']['enrollment'], policy.decode())

    def test_command_dispatch_observes_process_and_returns_direct_report(self):
        route = {'kind': 'agent', 'argv': [sys.executable, '-c',
                 'import json,sys; assert "packet" in json.load(sys.stdin); print('
                 + repr(json.dumps(report('P3'))) + ')'], 'timeout': 5}
        stages = []
        result, _ = runner.invoke(route, {}, contract.RUBRIC, stages.append)
        self.assertEqual(result, report('P3'))
        self.assertEqual(stages, ['process_started', 'report_returned'])

    def test_local_adapter_uses_loopback_and_requires_completed_output(self):
        route = {'kind': 'local', 'port': 5123, 'model': 'fixture', 'timeout': 5}
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = contract.canonical({'choices': [
            {'finish_reason': 'stop', 'message': {'content': json.dumps(report())}}]})
        opener = Mock()
        opener.open.return_value = response
        stages = []
        with patch.object(runner.urllib.request, 'build_opener', return_value=opener):
            self.assertEqual(runner.invoke(route, {}, contract.RUBRIC, stages.append)[0], report())
        self.assertEqual(opener.open.call_args.args[0].full_url, 'http://127.0.0.1:5123/v1/chat/completions')
        self.assertEqual(stages, ['local_request_started', 'service_acknowledged', 'report_returned'])
        sent = json.loads(opener.open.call_args.args[0].data)
        fields = sent['response_format']['json_schema']['schema']['properties']
        self.assertEqual(fields['summary']['maxLength'], contract.SUMMARY_LIMIT)
        self.assertEqual(fields['findings']['maxItems'], contract.REPORT_ITEM_LIMIT)
        finding = fields['findings']['items']['properties']
        self.assertEqual(finding['line']['minimum'], 1)
        self.assertEqual(finding['id']['pattern'], '^' + contract.FINDING_ID + '$')
        self.assertEqual(finding['title']['maxLength'], contract.TITLE_LIMIT)
        self.assertEqual(fields['resolutions']['maxItems'], 0)
        self.assertNotIn('maxLength', contract.REPORT_SCHEMA['properties']['summary'])
        with patch.object(runner.urllib.request, 'build_opener', return_value=opener):
            runner.invoke(route, {'prior_blockers': [{'id': 'existing'}]}, contract.RUBRIC, stages.append)
        sent = json.loads(opener.open.call_args.args[0].data)
        self.assertEqual(sent['response_format']['json_schema']['schema']['properties']
                         ['resolutions']['maxItems'], contract.REPORT_ITEM_LIMIT)

    def test_fallback_runs_on_transport_failure_only(self):
        current = target()
        owner = {'id': runner.creation.OWNER_ID, 'type': 'User'}
        api = Mock()
        api.call.side_effect = lambda method, path, payload=None: (
            {'body': payload['body'], 'user': owner} if method == 'POST' else owner)
        routes = [{'name': 'first', 'repository_id': current['repository_id']},
                  {'name': 'second', 'repository_id': current['repository_id']}]
        for attempts, expected, count in [
            ([OSError(), (report('P3'), b'fixture')], 'pass', 2),
            ([(report('P2'), b'fixture')], 'fail', 1),
            ([OSError(), OSError()], 'unavailable', 2)]:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as tmp,                     patch.object(runner, 'target', return_value=({'user': owner}, current['base_sha'])),                     patch.object(runner, 'freeze', return_value={'tuple': current}.copy()) as freeze,                     patch.object(runner, 'base_review_policy', return_value={}), patch.object(runner, 'page_comments', return_value=[]),                     patch.object(runner, 'invoke', side_effect=attempts) as invoke:
                freeze.side_effect = lambda *args: {'tuple': current}
                self.assertEqual(runner.capture(api, Path(tmp), None, current['repository'], 2, routes, []),
                                 expected)
                self.assertEqual(invoke.call_count, count)

    def test_format_diagnostics_omit_provider_error_bodies(self):
        current = target()
        owner = {'id': runner.creation.OWNER_ID, 'type': 'User'}
        api = Mock()
        api.call.return_value = owner
        routes = [{'name': name, 'repository_id': current['repository_id']}
                  for name in ('first', 'second', 'third')]
        errors = [contract.Invalid('invalid finding ID'), OSError('private provider body'),
                  contract.Invalid('unexpected diagnostic body')]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(runner, 'target', return_value=({'user': owner}, current['base_sha'])), \
                 patch.object(runner, 'freeze', side_effect=lambda *args: {'tuple': current}), \
                 patch.object(runner, 'base_review_policy', return_value={}), \
                 patch.object(runner, 'page_comments', return_value=[]), \
                 patch.object(runner, 'invoke', side_effect=errors):
                self.assertEqual(runner.capture(api, root, None, current['repository'], 2, routes, []),
                                 'unavailable')
            rows = [json.loads(line) for line in (root / 'progress.jsonl').read_text().splitlines()]
            reasons = [row['reason'] for row in rows
                       if row['stage'] == 'failed_to_return_a_usable_report']
        self.assertEqual(reasons, ['invalid finding ID', 'OSError', 'Invalid'])


class P3IssuesTests(unittest.TestCase):
    def test_issue_reconciliation_binds_assessment_to_app_approval_and_merge(self):
        api = Mock()
        prefix = '/repos/' + followups.app.REPOSITORY
        approved = dict(record(report('P3')), p3_actions=[action()])
        stamp = contract.utc()
        binding = approved['tuple']
        merge_sha = 'f' * 40
        pull = {'number': binding['pr'], 'node_id': binding['pr_node_id'], 'merged': True,
                'merged_by': {'id': followups.app.BOT_ID}, 'head': {'sha': binding['head_sha']},
                'merge_commit_sha': merge_sha, 'merged_at': stamp}
        review = {'id': 1, 'user': {'id': followups.app.BOT_ID}, 'state': 'APPROVED',
                  'commit_id': binding['head_sha'], 'submitted_at': stamp,
                  'body': contract.SIGNED_APPROVAL + contract.digest(contract.canonical(approved))}
        api.pages.return_value = [review]
        tag = {'id': 1, 'created_at': stamp, 'updated_at': stamp, 'body': contract.MARKER + 'fixture'}
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / 'runner'
            subprocess.run([contract.SSH_KEYGEN, '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True)
            policy = {'portable_review_signers': {'test': ' '.join(key.with_suffix('.pub').read_text().split()[:2])}}
            signed = contract.sign_record(approved, 'test', key, 1)
            tag['body'] = contract.MARKER + contract.canonical(signed).decode()
            encoded = followups.base64.b64encode(contract.canonical(policy)).decode()
            inputs = [{'sha': merge_sha, 'parents': [{'sha': binding['base_sha']}]},
                      {'encoding': 'base64', 'content': encoded}]
            with patch.object(followups.contract, 'verify_review_ref_guard') as guard, \
                 patch.object(followups.contract, 'signed_records', return_value=[tag]):
                api.request.side_effect = inputs
                self.assertEqual(followups.approved_record(api, prefix, pull), approved)
                guard.assert_called_once()
                api.request.side_effect = inputs
                review['body'] = contract.SIGNED_APPROVAL + '0' * 64
                with self.assertRaisesRegex(followups.contract.Invalid, 'approved P3 review record'):
                    followups.approved_record(api, prefix, pull)

    def test_legacy_app_approval_cannot_publish_even_with_action_shaped_data(self):
        api = Mock()
        stamp = contract.utc()
        merge = {'number': 2, 'merged': True, 'merged_by': {'id': followups.app.BOT_ID},
                 'head': {'sha': 'a' * 40}, 'merged_at': stamp}
        unsigned = dict(record(report('P3')), p3_actions=[action()])
        api.pages.return_value = [{
            'id': 1, 'user': {'id': followups.app.BOT_ID}, 'state': 'APPROVED', 'commit_id': 'a' * 40,
            'body': contract.APPROVAL + contract.digest(contract.canonical(unsigned)),
            'submitted_at': stamp,
        }]
        self.assertIsNone(followups.approved_record(api, '/repos/KleinPerkins/skills', merge))
        api.request.assert_not_called()

    def test_main_push_selects_a_squashed_pr_even_when_it_is_not_the_tip(self):
        before, merged, revision = 'c' * 40, 'd' * 40, 'e' * 40
        event = {'ref': 'refs/heads/main', 'deleted': False, 'before': before, 'after': revision}
        matching = {'number': 2, 'merged_at': 'now', 'merge_commit_sha': merged,
                    'base': {'ref': 'main'}}
        api = Mock()
        api.pages.side_effect = [
            [{'sha': merged}, {'sha': revision}],
            [matching, matching, dict(matching, number=3, merged_at=None),
             dict(matching, number=4, base={'ref': 'other'})],
            [dict(matching, number=5)],
        ]
        self.assertEqual(followups.pushed_merge_numbers(api, event, revision), [2])
        prefix = '/repos/' + followups.app.REPOSITORY
        self.assertEqual(api.pages.call_args_list[0].args, (prefix + f'/compare/{before}...{revision}',))
        self.assertEqual(api.pages.call_args_list[0].kwargs, {'key': 'commits'})
        self.assertEqual([call.args[0] for call in api.pages.call_args_list[1:]],
                         [prefix + f'/commits/{merged}/pulls', prefix + f'/commits/{revision}/pulls'])

    def test_push_rejects_unbound_refs_and_revisions(self):
        revision = 'e' * 40
        event = {'ref': 'refs/heads/main', 'deleted': False, 'before': 'd' * 40, 'after': revision}
        api = Mock()
        for invalid in (dict(event, ref='refs/heads/other'), dict(event, deleted=True),
                        dict(event, after='f' * 40), dict(event, before='0' * 40)):
            with self.subTest(event=invalid), self.assertRaises(followups.contract.Invalid):
                followups.pushed_merge_numbers(api, invalid, revision)
        api.pages.assert_not_called()

    def test_issue_is_actionable_and_retries_deduplicate_closed_issues(self):
        api = Mock()
        api.request.side_effect = [{'number': 2}, {'number': 42}, {'number': 2}]
        approved = record(report('P3'))
        approved['p3'].append(dict(finding('P3'), id='already-works'))
        approved['p3_actions'] = [action()]
        with patch.object(followups, 'approved_record', return_value=approved), \
             patch.object(followups, 'permalink', return_value='https://example.invalid/blob/a/calc.py#L2'):
            api.pages.return_value = []
            self.assertEqual(followups.file_issues(api, 2), 1)
            body = api.request.call_args.args[2]['body']
            self.assertEqual(api.request.call_args.args[2]['title'], action()['title'])
            self.assertIn(action()['acceptance'], body)
            self.assertIn(action()['proposed_change'], body)
            self.assertIn('When it happens', body)
            self.assertIn('calc.py#L2', body)
            api.pages.return_value = [{'body': body, 'state': 'closed'}]
            self.assertEqual(followups.file_issues(api, 2), 0)

    def test_no_issue_without_assessment_or_merged_line_link(self):
        api = Mock()
        api.pages.return_value = []
        approved = record(report('P3'))
        with patch.object(followups, 'approved_record', return_value=approved), \
             patch.object(followups, 'permalink', return_value=None):
            self.assertEqual(followups.file_issues(api, 2), 0)
            api.pages.assert_not_called()
            approved['p3_actions'] = [action()]
            self.assertEqual(followups.file_issues(api, 2), 0)
        self.assertTrue(all(len(call.args) == 1 for call in api.request.call_args_list))


if __name__ == '__main__':
    unittest.main()
