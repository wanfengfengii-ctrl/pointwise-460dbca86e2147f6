from tests.support import E, F, LiveCase, identity, report, step


class DeliveryTests(LiveCase):
    def test_normal_card(self):
        raw = [step(E, '蓝'), step(F, '红')]
        revision = self.freeze('normal-card', raw)
        job = self.open_job(revision)
        first = self.ticket(job)
        originals = [self.draw(job, first), self.draw(job, self.ticket(job))]
        self.assertEqual({'status': 'complete'}, self.next(job))
        card = self.seal(job)
        expected = [[revision, 0, E, '蓝'], [revision, 1, F, '红']]
        archive = self.workshop_get('/read', number=card['number'])
        self.assertEqual(expected, identity(archive['sources']))
        self.assertEqual([1, 2], [item['sequence'] for item in archive['sources']])
        self.assertEqual([item['receipt_id'] for item in originals], [item['receipt_id'] for item in archive['sources']])
        self.assertEqual(archive, card)
        self.assertEqual(card, self.seal(job))
        self.assertEqual(originals[0], self.receipt(job, first))
        report('n3', raw, expected, identity(originals), expected, identity(archive['sources']),
               ['shop/dispatch.py', 'plotter/strokes.py', 'delivery/inspection.py', 'delivery/records.py'],
               '蓝、红两笔按冻结位置 0、1 实画并原序封存。')

    def test_incomplete_card(self):
        revision = self.freeze('incomplete-card', [step(E, '蓝'), step(E, '黄')])
        job = self.open_job(revision)
        self.draw(job, self.ticket(job))
        self.assert_problem(409, 'incomplete_card', self.seal, job)
        second = self.ticket(job)
        self.assert_problem(409, 'incomplete_card', self.seal, job)
        self.assert_problem(404, 'unknown_card', self.workshop_get, '/read', number=1)
        self.assertEqual(1, len(self.view(job)['marks']))
        self.draw(job, second)
        card = self.seal(job)
        self.assertEqual([{'edge': E, 'colors': ['蓝', '黄']}], card['layers'])
        self.assertEqual([[revision, 0, E, '蓝'], [revision, 1, E, '黄']], identity(card['sources']))
        self.assertEqual(card, self.workshop_get('/read', number=card['number']))

    def test_empty_card(self):
        revision = self.freeze('empty-card', [])
        job = self.open_job(revision)
        self.assertEqual({'status': 'complete'}, self.next(job))
        card = self.seal(job)
        self.assertEqual(revision, card['revision_id'])
        self.assertEqual([], card['layers'])
        self.assertEqual([], card['sources'])
        self.assertEqual(card, self.workshop_get('/read', number=card['number']))
        target = self.freeze('too-late', [step(E, '蓝')])
        self.assert_problem(409, 'job_complete', self.change, 'done', job, target)

    def test_replay_after_advance_and_archive_replay(self):
        revision = self.freeze('archive', [step(E, '蓝'), step(F, '红')])
        job = self.open_job(revision)
        first = self.ticket(job)
        receipt = self.draw(job, first)
        self.draw(job, self.ticket(job))
        card = self.seal(job)
        self.restart_workshop()
        self.assertEqual(receipt, self.draw(job, first))
        self.assertEqual(receipt, self.receipt(job, first))
        self.assertEqual(2, len(self.view(job)['marks']))
        self.assertEqual(card, self.seal(job))
        self.assertEqual(card, self.workshop_get('/read', number=card['number']))
        self.assert_problem(404, 'unknown_card', self.workshop_get, '/read', number=card['number'] + 1)
