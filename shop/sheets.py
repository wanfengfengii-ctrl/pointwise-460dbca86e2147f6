from dataclasses import dataclass

from workshop_core import Problem


@dataclass(frozen=True)
class SheetBinding:
    job_id: int
    sheet_id: str


class SheetStore:
    schema = '''
        CREATE TABLE IF NOT EXISTS sheets (
            sheet_id TEXT PRIMARY KEY,
            job_id INTEGER NOT NULL UNIQUE REFERENCES jobs(job_id)
        );
    '''

    def bind(self, connection, job_id, sheet_id):
        occupied = connection.execute('SELECT 1 FROM sheets WHERE sheet_id = ?', (sheet_id,)).fetchone()
        if occupied is not None:
            raise Problem(409, 'sheet_already_bound')
        connection.execute('INSERT INTO sheets(sheet_id, job_id) VALUES (?, ?)', (sheet_id, job_id))
        return SheetBinding(job_id, sheet_id)

    def for_job(self, connection, job_id):
        row = connection.execute('SELECT sheet_id FROM sheets WHERE job_id = ?', (job_id,)).fetchone()
        if row is None:
            raise Problem(404, 'unknown_sheet_binding')
        return SheetBinding(job_id, row['sheet_id'])
