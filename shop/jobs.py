from dataclasses import dataclass

from workshop_core import Problem, key_value, positive_id


@dataclass(frozen=True)
class Job:
    job_id: int
    sheet_id: str
    revision_id: int

    def wire(self):
        return {'job_id': self.job_id, 'sheet_id': self.sheet_id, 'revision_id': self.revision_id}

    @classmethod
    def from_wire(cls, value):
        if not isinstance(value, dict):
            raise Problem(400, 'invalid_job')
        return cls(positive_id(value.get('job_id')), key_value(value.get('sheet_id')),
                   positive_id(value.get('revision_id')))


class JobStore:
    schema = '''
        CREATE TABLE IF NOT EXISTS jobs (
            job_id INTEGER PRIMARY KEY,
            revision_id INTEGER NOT NULL REFERENCES revisions(revision_id)
        );
    '''

    def __init__(self, db, revisions, sheets):
        self.db = db
        self.revisions = revisions
        self.sheets = sheets

    def open(self, revision_id, sheet_id):
        with self.db.transaction(write=True) as connection:
            self.revisions.get(connection, revision_id)
            cursor = connection.execute('INSERT INTO jobs(revision_id) VALUES (?)', (revision_id,))
            binding = self.sheets.bind(connection, cursor.lastrowid, sheet_id)
            return Job(binding.job_id, binding.sheet_id, revision_id)

    def get(self, connection, job_id):
        row = connection.execute('SELECT revision_id FROM jobs WHERE job_id = ?', (job_id,)).fetchone()
        if row is None:
            raise Problem(404, 'unknown_job')
        binding = self.sheets.for_job(connection, job_id)
        return Job(job_id, binding.sheet_id, row['revision_id'])
