from tests.support import E, F, LiveCase, step


class PlotterTests(LiveCase):
    def test_wrong_sheet(self):
        revision = self.freeze('two-papers', [step(E, '蓝'), step(F, '红')])
        first = self.open_job(revision, 'paper-one')
        second = self.open_job(revision, 'paper-two')
        ticket = self.ticket(first)
        self.assert_problem(409, 'wrong_sheet', self.draw, second, ticket)
        self.assertEqual([], self.view(first)['marks'])
        self.assertEqual([], self.view(second)['marks'])
        self.assert_problem(404, 'unknown_receipt', self.receipt, first, ticket)
        self.assert_problem(404, 'unknown_receipt', self.receipt, second, ticket)
        original = self.draw(first, ticket)
        self.assertEqual(1, original['sequence'])
        self.assertEqual(original, self.receipt(first, ticket))
        self.assertEqual([], self.view(second)['marks'])

    def test_bound_sheet(self):
        draft = self.workshop_post('/proof', draft_key='unfrozen', steps=[step(E, '蓝')])
        self.assert_problem(404, 'unknown_revision', self.open_job, draft['version'])
        revision = self.workshop_post('/freeze', draft_key='unfrozen', version=draft['version'])['revision_id']
        job = self.open_job(revision)
        self.assert_problem(409, 'sheet_already_bound', self.open_job, revision)
        self.assert_problem(404, 'unknown_job', self.workshop_get, '/internal/job', job_id=job + 1)
        self.assert_problem(404, 'unknown_session', self.view, job + 1)
        self.assertEqual('paper-one', self.draw(job, self.ticket(job))['sheet_id'])
        self.assertEqual(1, len(self.view(job)['marks']))

    def test_dispatch_without_draw(self):
        revision = self.freeze('wait-for-draw', [step(E, '蓝'), step(E, '蓝')])
        job = self.open_job(revision)
        first = self.next(job)
        again = self.next(job)
        self.assertEqual('ready', first['progress'])
        self.assertEqual('awaiting_receipt', again['progress'])
        self.assertEqual(first['ticket'], again['ticket'])
        self.assertEqual([], self.view(job)['marks'])
        self.assert_problem(404, 'unknown_receipt', self.receipt, job, first['ticket'])
        self.draw(job, first['ticket'])
        second = self.ticket(job)
        self.assertNotEqual(first['ticket']['payload']['ticket_id'], second['payload']['ticket_id'])
        self.assertEqual(1, second['payload']['position'])
        self.draw(job, second)
        self.assertEqual(['蓝', '蓝'], self.seal(job)['layers'][0]['colors'])
