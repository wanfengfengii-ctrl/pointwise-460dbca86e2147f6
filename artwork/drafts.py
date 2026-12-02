import json

from artwork.proof import make_proof
from workshop_core import Problem, json_text, key_value


class DraftStore:
    schema = '''
        CREATE TABLE IF NOT EXISTS proofs (
            draft_key TEXT NOT NULL,
            version INTEGER NOT NULL,
            document TEXT NOT NULL,
            PRIMARY KEY (draft_key, version)
        );
    '''

    def __init__(self, db):
        self.db = db

    @staticmethod
    def latest_version(connection, draft_key):
        return connection.execute(
            'SELECT MAX(version) FROM proofs WHERE draft_key = ?', (draft_key,)
        ).fetchone()[0]

    @staticmethod
    def save(connection, draft_key, version, proof):
        document = proof.wire()
        connection.execute('INSERT INTO proofs VALUES (?, ?, ?)',
                           (draft_key, version, json_text(document)))
        return {'draft_key': draft_key, 'version': version, 'current': True, **document}

    def submit(self, draft_key, raw_steps):
        draft_key = key_value(draft_key)
        proof = make_proof(raw_steps)
        with self.db.transaction(write=True) as connection:
            version = (self.latest_version(connection, draft_key) or 0) + 1
            return self.save(connection, draft_key, version, proof)

    def get_proof(self, connection, draft_key, version=None):
        latest = self.latest_version(connection, draft_key)
        if latest is None:
            raise Problem(404, 'unknown_draft')
        if version is None:
            version = latest
        row = connection.execute(
            'SELECT document FROM proofs WHERE draft_key = ? AND version = ?', (draft_key, version)
        ).fetchone()
        if row is None:
            raise Problem(404, 'unknown_proof')
        return {
            'draft_key': draft_key,
            'version': version,
            'current': version == latest,
            **json.loads(row['document']),
        }

    def seed_if_missing(self, draft_key, raw_steps):
        draft_key = key_value(draft_key)
        with self.db.transaction(write=True) as connection:
            if self.latest_version(connection, draft_key) is not None:
                return False
            self.save(connection, draft_key, 1, make_proof(raw_steps))
            return True

    def list_current(self):
        with self.db.transaction() as connection:
            return [dict(row) for row in connection.execute('''
                SELECT draft_key, MAX(version) AS version
                FROM proofs GROUP BY draft_key ORDER BY draft_key
            ''')]
