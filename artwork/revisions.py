from dataclasses import dataclass
import json

from artwork.proof import Step
from workshop_core import Problem, json_text, key_value, positive_id


@dataclass(frozen=True)
class FrozenRevision:
    revision_id: int
    draft_key: str
    version: int
    steps: tuple[Step, ...]

    def wire(self):
        return {
            'revision_id': self.revision_id,
            'draft_key': self.draft_key,
            'version': self.version,
            'steps': [step.wire() for step in self.steps],
        }

    @classmethod
    def from_wire(cls, document):
        if not isinstance(document, dict) or not isinstance(document.get('steps'), list):
            raise Problem(400, 'invalid_revision')
        steps = tuple(Step.from_wire(step) for step in document['steps'])
        if any(step.position != position for position, step in enumerate(steps)):
            raise Problem(400, 'invalid_revision_order')
        return cls(positive_id(document.get('revision_id')), key_value(document.get('draft_key')),
                   positive_id(document.get('version')), steps)


class RevisionStore:
    schema = '''
        CREATE TABLE IF NOT EXISTS revisions (
            revision_id INTEGER PRIMARY KEY,
            draft_key TEXT NOT NULL,
            version INTEGER NOT NULL,
            steps TEXT NOT NULL,
            UNIQUE (draft_key, version),
            FOREIGN KEY (draft_key, version) REFERENCES proofs(draft_key, version)
        );
    '''

    def __init__(self, db, drafts):
        self.db = db
        self.drafts = drafts

    def freeze(self, draft_key, version):
        with self.db.transaction(write=True) as connection:
            proof = self.drafts.get_proof(connection, draft_key, version)
            if not proof['current']:
                raise Problem(409, 'stale_proof')
            connection.execute('''
                INSERT INTO revisions(draft_key, version, steps) VALUES (?, ?, ?)
                ON CONFLICT(draft_key, version) DO NOTHING
            ''', (draft_key, version, json_text(proof['steps'])))
            row = connection.execute('''
                SELECT revision_id FROM revisions WHERE draft_key = ? AND version = ?
            ''', (draft_key, version)).fetchone()
            return self.get(connection, row['revision_id'])

    def get(self, connection, revision_id):
        row = connection.execute('SELECT * FROM revisions WHERE revision_id = ?',
                                 (revision_id,)).fetchone()
        if row is None:
            raise Problem(404, 'unknown_revision')
        return FrozenRevision.from_wire({**dict(row), 'steps': json.loads(row['steps'])})
