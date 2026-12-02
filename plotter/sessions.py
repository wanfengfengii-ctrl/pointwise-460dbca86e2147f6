from dataclasses import dataclass
import json

from artwork.proof import Step
from shop.sheets import SheetBinding
from workshop_core import Problem, json_text


@dataclass(frozen=True)
class Session:
    binding: SheetBinding
    initial_revision_id: int
    revision_id: int
    generation: int
    active_change_id: str | None
    plan: tuple[Step, ...]
    cursor: int

    @property
    def job_id(self):
        return self.binding.job_id

    @property
    def sheet_id(self):
        return self.binding.sheet_id

    @property
    def next_step(self):
        return self.plan[self.cursor] if self.cursor < len(self.plan) else None


class SessionStore:
    schema = '''
        CREATE TABLE IF NOT EXISTS sessions (
            job_id INTEGER PRIMARY KEY,
            sheet_id TEXT NOT NULL UNIQUE,
            initial_revision_id INTEGER NOT NULL,
            revision_id INTEGER NOT NULL,
            generation INTEGER NOT NULL,
            active_change_id TEXT,
            plan TEXT NOT NULL,
            cursor INTEGER NOT NULL
        );
    '''

    def mount(self, connection, job, revision):
        if job.revision_id != revision.revision_id:
            raise Problem(409, 'initial_revision_conflict')
        row = connection.execute('''
            SELECT job_id, sheet_id, initial_revision_id FROM sessions
            WHERE job_id = ? OR sheet_id = ?
        ''', (job.job_id, job.sheet_id)).fetchone()
        if row is not None:
            if tuple(row) != (job.job_id, job.sheet_id, job.revision_id):
                raise Problem(409, 'mount_conflict')
            return self.get(connection, job.job_id)
        connection.execute('''
            INSERT INTO sessions VALUES (?, ?, ?, ?, 0, NULL, ?, 0)
        ''', (job.job_id, job.sheet_id, revision.revision_id, revision.revision_id,
              json_text([step.wire() for step in revision.steps])))
        return self.get(connection, job.job_id)

    def get(self, connection, job_id):
        row = connection.execute('SELECT * FROM sessions WHERE job_id = ?', (job_id,)).fetchone()
        if row is None:
            raise Problem(404, 'unknown_session')
        plan = tuple(Step.from_wire(step) for step in json.loads(row['plan']))
        return Session(SheetBinding(job_id, row['sheet_id']), row['initial_revision_id'],
                       row['revision_id'], row['generation'], row['active_change_id'], plan, row['cursor'])

    def advance(self, connection, session):
        connection.execute('UPDATE sessions SET cursor = cursor + 1 WHERE job_id = ?', (session.job_id,))

    def activate(self, connection, session, change_id, revision_id, remaining):
        connection.execute('''
            UPDATE sessions SET plan = ?, cursor = 0, revision_id = ?,
                generation = generation + 1, active_change_id = ? WHERE job_id = ?
        ''', (json_text([step.wire() for step in remaining]), revision_id, change_id, session.job_id))
