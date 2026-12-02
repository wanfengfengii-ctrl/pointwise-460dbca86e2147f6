from dataclasses import dataclass
import json

from artwork.proof import Step
from workshop_core import Problem, json_text, key_value, positive_id


@dataclass(frozen=True)
class StepTicket:
    ticket_id: int
    job_id: int
    sheet_id: str
    generation: int
    revision_id: int
    step: Step

    def wire(self):
        return {
            'ticket_id': self.ticket_id,
            'job_id': self.job_id,
            'sheet_id': self.sheet_id,
            'generation': self.generation,
            'revision_id': self.revision_id,
            **self.step.wire(),
        }

    @classmethod
    def from_wire(cls, value):
        generation = value.get('generation')
        if type(generation) is not int or generation < 0:
            raise Problem(400, 'invalid_generation')
        return cls(positive_id(value.get('ticket_id')), positive_id(value.get('job_id')),
                   key_value(value.get('sheet_id')), generation, positive_id(value.get('revision_id')),
                   Step.from_wire(value))


class TicketStore:
    schema = '''
        CREATE TABLE IF NOT EXISTS tickets (
            ticket_id INTEGER PRIMARY KEY,
            job_id INTEGER NOT NULL REFERENCES jobs(job_id),
            generation INTEGER NOT NULL,
            revision_id INTEGER NOT NULL REFERENCES revisions(revision_id),
            position INTEGER NOT NULL,
            edge TEXT NOT NULL,
            color TEXT NOT NULL,
            UNIQUE (job_id, generation, position)
        );
    '''

    def get_or_issue(self, connection, job, generation, revision_id, step):
        connection.execute('''
            INSERT INTO tickets(job_id, generation, revision_id, position, edge, color)
            VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(job_id, generation, position) DO NOTHING
        ''', (job.job_id, generation, revision_id, step.position, json_text(step.edge.wire()), step.color))
        ticket = self.for_step(connection, job, generation, step.position)
        if ticket.revision_id != revision_id or ticket.step != step:
            raise Problem(409, 'ticket_identity_conflict')
        return ticket

    def for_step(self, connection, job, generation, position):
        row = connection.execute('''
            SELECT ticket_id FROM tickets WHERE job_id = ? AND generation = ? AND position = ?
        ''', (job.job_id, generation, position)).fetchone()
        return None if row is None else self.get(connection, row['ticket_id'])

    def get(self, connection, ticket_id):
        row = connection.execute('''
            SELECT tickets.*, sheets.sheet_id FROM tickets
            JOIN sheets USING (job_id) WHERE ticket_id = ?
        ''', (ticket_id,)).fetchone()
        if row is None:
            raise Problem(404, 'unknown_ticket')
        return StepTicket.from_wire({**dict(row), 'edge': json.loads(row['edge'])})
