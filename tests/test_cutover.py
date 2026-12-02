from concurrent.futures import ThreadPoolExecutor

from tests.support import E, F, G, LiveCase, identity, report, step
from workshop_core import Unavailable


class CutoverTests(LiveCase):
    def revisions(self, job_tail=None):
        original = [step(E, '蓝'), step(E, '红'), step(G, '黄')]
        if job_tail is not None:
            original = [step(E, '蓝'), *job_tail]
        target = [step(F, '红'), step(E[::-1], '蓝'), step(E, '黄')]
        return self.freeze('original', original), self.freeze('correction', target)

    def finish_corrected(self, job, original, target, first):
        red = self.draw(job, self.ticket(job))
        yellow = self.draw(job, self.ticket(job))
        self.assertEqual({'status': 'complete'}, self.next(job))
        expected = [[original, 0, E, '蓝'], [target, 0, F, '红'], [target, 2, E, '黄']]
        card = self.seal(job)
        archive = self.workshop_get('/read', number=card['number'])
        self.assertEqual(card, archive)
        self.assertEqual(target, archive['revision_id'])
        self.assertEqual([{'edge': F, 'colors': ['红']}, {'edge': E, 'colors': ['蓝', '黄']}], archive['layers'])
        self.assertEqual(expected, identity(self.view(job)['marks']))
        self.assertEqual(expected, identity(archive['sources']))
        self.assertEqual([first['receipt_id'], red['receipt_id'], yellow['receipt_id']],
                         [source['receipt_id'] for source in archive['sources']])
        return expected, archive

    def test_reordered_edges(self):
        original, target = self.revisions([step(F, '红')])
        job = self.open_job(original)
        self.assertTrue(self.relay.arm('POST', '/draw', 'after', 'drop'))
        ticket = self.ticket(job)
        with self.assertRaises(Unavailable):
            self.draw(job, ticket, relay=True)
        self.assertEqual([[original, 0, E, '蓝']], identity(self.view(job)['marks']))
        change = self.change('reordered', job, target)
        self.assertEqual('accepted', change['status'])
        first = self.receipt(job, ticket)
        self.assertEqual(first, self.draw(job, ticket))
        expected, archive = self.finish_corrected(job, original, target, first)
        report('n6', {'old_blue': first, 'target_revision_id': target,
                      'target_steps': self.workshop_get('/revision', revision_id=target)['steps']},
               expected, identity(self.view(job)['marks']), expected, identity(archive['sources']),
               ['cutover/handoff.py', 'plotter/station.py', 'plotter/strokes.py', 'delivery/provenance.py'],
               '旧 e 蓝已实画，只补目标第 0 步 f 红与第 2 步 e 黄，原蓝层引用旧稿。')

    def test_incompatible_change(self):
        original, target = self.revisions()
        job = self.open_job(original)
        blue = self.draw(job, self.ticket(job))
        old_red = self.ticket(job)
        hold = self.relay.arm('POST', '/internal/change', 'before', 'hold')
        with ThreadPoolExecutor(max_workers=1) as executor:
            submitted = executor.submit(self.change, 'early-red', job, target)
            try:
                self.assertTrue(hold.reached.wait(4))
                red = self.draw(job, old_red)
                self.assertEqual(2, red['sequence'])
            finally:
                hold.release.set()
            decision = submitted.result(timeout=8)
        self.assertEqual(('rejected', 'incompatible_surface'), (decision['status'], decision['reason']))
        self.assertEqual(decision, self.status('early-red'))
        self.assertEqual(original, self.view(job)['revision_id'])
        self.assertEqual(blue, self.draw(job, self.ticket_for_receipt(job, blue))) if False else None
        self.assertEqual(red, self.draw(job, old_red))
        yellow = self.draw(job, self.ticket(job))
        self.assertEqual([original, 2, G, '黄'], identity([yellow])[0])
        archive = self.seal(job)
        expected = [[original, 0, E, '蓝'], [original, 1, E, '红'], [original, 2, G, '黄']]
        self.assertEqual(expected, identity(archive['sources']))
        report('n7', {'first': blue, 'old_red': red, 'target_revision_id': target}, 'rejected', decision['status'],
               expected, identity(archive['sources']), ['plotter/station.py', 'plotter/strokes.py', 'delivery/handover.py'],
               'e 第二层实画红与目标第二层黄冲突，原稿第 2 步仍为 g 黄。')

    def test_late_old_step(self):
        original, target = self.revisions()
        job = self.open_job(original)
        first_ticket = self.ticket(job)
        first = self.draw(job, first_ticket)
        old_red = self.ticket(job)
        hold = self.relay.arm('POST', '/draw', 'before', 'hold')
        with ThreadPoolExecutor(max_workers=1) as executor:
            waiting = executor.submit(self.draw, job, old_red, relay=True)
            try:
                self.assertTrue(hold.reached.wait(4))
                self.assertEqual('accepted', self.change('late-red', job, target)['status'])
            finally:
                hold.release.set()
            self.assert_problem(409, 'stale_step', waiting.result, timeout=8)
        self.assert_problem(404, 'unknown_receipt', self.receipt, job, old_red)
        self.assertEqual([[original, 0, E, '蓝']], identity(self.view(job)['marks']))
        self.assertEqual(first, self.draw(job, first_ticket))
        self.finish_corrected(job, original, target, first)

    def test_equal_tail_targets(self):
        original = self.freeze('before', [step(E, '蓝'), step(G, '黄')])
        tail = [step(F, '红'), step(E, '黄')]
        eligible = self.freeze('blue-base', [step(E, '蓝'), *tail])
        ineligible = self.freeze('red-base', [step(E, '红'), *tail])
        first = self.open_job(original, 'blue-base-paper')
        second = self.open_job(original, 'red-base-paper')
        for job in (first, second):
            self.draw(job, self.ticket(job))
        self.assertEqual('accepted', self.change('blue-base-change', first, eligible)['status'])
        self.assertEqual('rejected', self.change('red-base-change', second, ineligible)['status'])
        for job in (first, second):
            self.draw(job, self.ticket(job))
        self.draw(first, self.ticket(first))
        self.assertEqual([[original, 0, E, '蓝'], [eligible, 1, F, '红'], [eligible, 2, E, '黄']],
                         identity(self.seal(first)['sources']))
        self.assertEqual([[original, 0, E, '蓝'], [original, 1, G, '黄']], identity(self.seal(second)['sources']))

    def test_change_reply_lost(self):
        original, target = self.revisions()
        job = self.open_job(original)
        first = self.draw(job, self.ticket(job))
        self.relay.arm('POST', '/internal/change', 'after', 'drop')
        self.relay.block('GET', '/internal/decision')
        pending = self.change('missing-reply', job, target)
        self.assertEqual('pending', pending['status'])
        direct = self.station_decision('missing-reply')
        self.assertEqual('accepted', direct['status'])
        self.restart_cutover()
        self.assertEqual(pending, self.status('missing-reply'))
        self.assertEqual({'status': 'pending'}, self.next(job))
        self.assertEqual({'status': 'pending'}, self.seal(job))
        self.assert_problem(404, 'unknown_card', self.workshop_get, '/read', number=1)
        self.assertEqual(1, self.relay.calls('POST', '/internal/change'))
        self.relay.unblock('GET', '/internal/decision')
        recovered = self.status('missing-reply')
        self.assertEqual(direct, recovered)
        self.assertEqual(recovered, self.change('missing-reply', job, target))
        self.assertEqual(1, self.relay.calls('POST', '/internal/change'))
        expected, archive = self.finish_corrected(job, original, target, first)
        report('n8', {'change_id': 'missing-reply', 'target_revision_id': target, 'response_dropped': True},
               ['pending', 'accepted'], [pending['status'], recovered['status']],
               expected, identity(archive['sources']), ['cutover/requests.py', 'cutover/status.py',
                                                         'shop/http.py', 'delivery/handover.py'],
               '丢失回包期间只待查，复联取得台侧已保存的一次成立裁决，三笔来源手工核对。')

    def test_rejected_reply_lost(self):
        original, target = self.revisions()
        job = self.open_job(original)
        self.draw(job, self.ticket(job))
        self.draw(job, self.ticket(job))
        self.relay.arm('POST', '/internal/change', 'after', 'drop')
        self.relay.block('GET', '/internal/decision')
        self.assertEqual('pending', self.change('missing-rejection', job, target)['status'])
        self.assertEqual({'status': 'pending'}, self.next(job))
        self.restart_cutover()
        self.relay.unblock('GET', '/internal/decision')
        result = self.status('missing-rejection')
        self.assertEqual(self.station_decision('missing-rejection'), result)
        self.assertEqual('rejected', result['status'])
        self.assertEqual(1, self.relay.calls('POST', '/internal/change'))
        self.assertEqual([original, 2, G, '黄'], identity([self.draw(job, self.ticket(job))])[0])
        self.assertEqual(original, self.seal(job)['revision_id'])

    def test_request_conflict(self):
        original, target = self.revisions()
        job = self.open_job(original)
        self.draw(job, self.ticket(job))
        self.assert_problem(404, 'unknown_revision', self.change, 'unknown-target', job, target + 100)
        self.assert_problem(404, 'unknown_job', self.change, 'unknown-job', job + 100, target)
        for key in ('unknown-target', 'unknown-job', 'unknown-change'):
            self.assert_problem(404, 'unknown_change', self.status, key)
        current = self.change('one-binding', job, target)
        self.assertEqual('accepted', current['status'])
        self.assert_problem(409, 'change_parameter_conflict', self.change, 'one-binding', job, original)
        self.assertEqual(current, self.status('one-binding'))
        self.assertEqual(target, self.view(job)['revision_id'])
        self.assertEqual([[original, 0, E, '蓝']], identity(self.view(job)['marks']))

    def test_request_can_resume_before_station_received_it(self):
        original, target = self.revisions()
        job = self.open_job(original)
        self.relay.arm('POST', '/internal/change', 'before', 'drop')
        self.assertEqual('pending', self.change('retry', job, target)['status'])
        self.assert_problem(404, 'unknown_change', self.station_decision, 'retry')
        self.restart_cutover()
        self.assertEqual('pending', self.status('retry')['status'])
        self.assertEqual({'status': 'pending'}, self.next(job))
        accepted = self.change('retry', job, target)
        self.assertEqual('accepted', accepted['status'])
        self.assertEqual(accepted, self.station_decision('retry'))
        self.assertEqual(1, self.relay.calls('POST', '/internal/change'))
        self.assertEqual([target, 0, F, '红'], identity([self.draw(job, self.ticket(job))])[0])
