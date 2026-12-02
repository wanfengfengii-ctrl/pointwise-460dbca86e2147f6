from initialize import read_samples, seed
from tests.support import E, F, LiveCase, identity, report, step


class ProofTests(LiveCase):
    def test_edge_layers(self):
        steps = [step(E, '蓝'), step(E[::-1], '黄')]
        proof = self.workshop_post('/proof', draft_key='reversed', steps=steps)
        expected_layers = [{'edge': E, 'colors': ['蓝', '黄']}]
        self.assertEqual(expected_layers, proof['layers'])
        self.assertFalse(proof['empty'])
        revision = self.workshop_post('/freeze', draft_key='reversed', version=proof['version'])
        expected_steps = [{'position': 0, **step(E, '蓝')}, {'position': 1, **step(E, '黄')}]
        self.assertEqual(expected_steps, revision['steps'])
        self.assertEqual(revision, self.workshop_get('/revision', revision_id=revision['revision_id']))
        report('n1', steps, expected_layers, proof['layers'], expected_steps, revision['steps'],
               ['artwork/edges.py', 'artwork/proof.py', 'artwork/revisions.py'],
               '两个端点互换仍为同一条边，按输入次序为蓝、黄，各占一个稿内位置。')

    def test_empty_revision(self):
        proof = self.workshop_post('/proof', draft_key='empty', steps=[])
        self.assertTrue(proof['empty'])
        self.assertEqual([], proof['layers'])
        revision = self.workshop_post('/freeze', draft_key='empty', version=proof['version'])
        self.assertEqual([], revision['steps'])

    def test_repeat_color(self):
        raw = [step(E, '蓝'), step(E, '蓝'), step(E, '黄')]
        proof = self.workshop_post('/proof', draft_key='double-blue', steps=raw)
        self.assertEqual([{'edge': E, 'colors': ['蓝', '蓝', '黄']}], proof['layers'])
        revision = self.workshop_post('/freeze', draft_key='double-blue', version=proof['version'])
        self.assertEqual([{'position': position, **item} for position, item in enumerate(raw)],
                         revision['steps'])

    def test_invalid_edge(self):
        prior = self.workshop_post('/proof', draft_key='kept', steps=[step(E, '蓝')])
        bad = [step(E, '黄'), step([[0, 0], [1, 1]], '蓝')]
        self.assert_problem(400, 'invalid_edge', self.workshop_post, '/proof', draft_key='partial', steps=bad)
        self.assert_problem(400, 'invalid_edge', self.workshop_post, '/proof', draft_key='kept', steps=bad)
        self.restart_workshop()
        self.assertEqual([{'draft_key': 'kept', 'version': prior['version']}], self.workshop_get('/drafts')['drafts'])
        self.assert_problem(404, 'unknown_draft', self.workshop_get, '/proof', draft_key='partial')
        self.assertEqual(prior, self.workshop_get('/proof', draft_key='kept'))
        frozen = self.workshop_post('/freeze', draft_key='kept', version=prior['version'])
        self.assertEqual([{'position': 0, **step(E, '蓝')}], frozen['steps'])

    def test_invalid_edge_shapes_and_unknown_color(self):
        for edge in ([[0, 0], [0, 0]], [[0, 0], [2, 0]], [[0, 0], [1.0, 0]], [[False, 0], [1, 0]]):
            with self.subTest(edge=edge):
                self.assert_problem(400, 'invalid_edge', self.workshop_post, '/proof',
                                    draft_key='bad-edge', steps=[step(edge, '蓝')])
        good = self.workshop_post('/proof', draft_key='known-color', steps=[step(F, '红')])
        self.assert_problem(400, 'unknown_color', self.workshop_post, '/proof', draft_key='known-color',
                            steps=[step(E, '蓝'), step(F, '墨')])
        self.assertEqual(good, self.workshop_get('/proof', draft_key='known-color'))
        self.assertEqual([{'draft_key': 'known-color', 'version': 1}], self.workshop_get('/drafts')['drafts'])

    def test_stale_proof(self):
        first = self.workshop_post('/proof', draft_key='new-edition', steps=[step(E, '蓝')])
        earlier = self.workshop_post('/freeze', draft_key='new-edition', version=first['version'])
        second = self.workshop_post('/proof', draft_key='new-edition', steps=[step(F, '红')])
        self.assertFalse(self.workshop_get('/proof', draft_key='new-edition', version=first['version'])['current'])
        self.assert_problem(409, 'stale_proof', self.workshop_post, '/freeze',
                            draft_key='new-edition', version=first['version'])
        later = self.workshop_post('/freeze', draft_key='new-edition', version=second['version'])
        self.assertNotEqual(earlier['revision_id'], later['revision_id'])
        self.assertEqual(earlier, self.workshop_get('/revision', revision_id=earlier['revision_id']))
        self.assertEqual([{'position': 0, **step(F, '红')}], later['steps'])
        self.assert_problem(404, 'unknown_draft', self.workshop_post, '/freeze', draft_key='missing', version=1)
        self.assert_problem(404, 'unknown_proof', self.workshop_post, '/freeze', draft_key='new-edition', version=9)

    def test_seed_rerun_and_sample_workflow(self):
        sample_keys = [item['draft_key'] for item in read_samples()]
        self.assertEqual({'created': sample_keys, 'retained': []}, seed(self.workshop.url))
        edited = self.workshop_post('/proof', draft_key='sample-basic', steps=[step(E, '黄'), step(F, '红')])
        own = self.workshop_post('/proof', draft_key='author-own', steps=[step(F, '蓝')])
        for repeat in range(2):
            with self.subTest(repeat=repeat):
                self.assertEqual({'created': [], 'retained': sample_keys}, seed(self.workshop.url))
        self.assertEqual(len(sample_keys) + 1, len(self.workshop_get('/drafts')['drafts']))
        self.assertEqual(edited, self.workshop_get('/proof', draft_key='sample-basic'))
        self.assertEqual(own, self.workshop_get('/proof', draft_key='author-own'))
        revision = self.workshop_post('/freeze', draft_key='sample-basic', version=edited['version'])['revision_id']
        job = self.open_job(revision)
        self.draw(job, self.ticket(job))
        self.draw(job, self.ticket(job))
        sealed = self.seal(job)
        self.assertEqual(sealed, self.workshop_get('/read', number=sealed['number']))
        self.assertEqual([[revision, 0, E, '黄'], [revision, 1, F, '红']], identity(sealed['sources']))
