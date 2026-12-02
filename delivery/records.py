from dataclasses import dataclass
import json

from workshop_core import json_text


@dataclass(frozen=True)
class FinishedCard:
    number: int
    job_id: int
    sheet_id: str
    revision_id: int
    layers: list
    sources: list
    take_receipt: dict | None = None

    def wire(self):
        result = {
            'status': 'sealed',
            'number': self.number,
            'job_id': self.job_id,
            'sheet_id': self.sheet_id,
            'revision_id': self.revision_id,
            'layers': self.layers,
            'sources': self.sources,
        }
        if self.take_receipt is not None:
            result['take_receipt'] = self.take_receipt
        return result

    @classmethod
    def from_row(cls, row):
        if row is None:
            return None
        document = json.loads(row['document'])
        return cls(row['number'], row['job_id'], document.pop('sheet_id'),
                   document.pop('revision_id'), document.pop('layers'),
                   document.pop('sources'), document.pop('take_receipt', None))


class CardStore:
    schema = '''
        CREATE TABLE IF NOT EXISTS cards (
            number INTEGER PRIMARY KEY,
            job_id INTEGER NOT NULL UNIQUE REFERENCES jobs(job_id),
            document TEXT NOT NULL
        );
    '''

    def __init__(self, db):
        self.db = db

    def put_once(self, job, revision, layers, sources, take_receipt=None):
        document = {'sheet_id': job.sheet_id, 'revision_id': revision.revision_id,
                    'layers': layers, 'sources': [source.wire() for source in sources]}
        if take_receipt is not None:
            document['take_receipt'] = take_receipt
        with self.db.transaction(write=True) as connection:
            connection.execute('''
                INSERT INTO cards(job_id, document) VALUES (?, ?)
                ON CONFLICT(job_id) DO NOTHING
            ''', (job.job_id, json_text(document)))
            return self.get_by_job(job.job_id, connection)

    def get_by_job(self, job_id, connection=None):
        if connection is None:
            with self.db.transaction() as read:
                return self.get_by_job(job_id, read)
        row = connection.execute('SELECT * FROM cards WHERE job_id = ?', (job_id,)).fetchone()
        return FinishedCard.from_row(row)

    def get_by_number(self, number):
        with self.db.transaction() as connection:
            row = connection.execute('SELECT * FROM cards WHERE number = ?', (number,)).fetchone()
            return FinishedCard.from_row(row)
