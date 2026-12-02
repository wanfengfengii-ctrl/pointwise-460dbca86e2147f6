from dataclasses import dataclass
import json

from artwork.proof import Step, layers_by_edge


@dataclass(frozen=True)
class Mark:
    sequence: int
    ticket_id: int
    receipt_id: str
    revision_id: int
    step: Step

    def wire(self):
        return {
            'sequence': self.sequence,
            'ticket_id': self.ticket_id,
            'receipt_id': self.receipt_id,
            'revision_id': self.revision_id,
            **self.step.wire(),
        }

    @classmethod
    def from_wire(cls, data):
        return cls(data['sequence'], data['ticket_id'], data['receipt_id'],
                   data['revision_id'], Step.from_wire(data))

    @classmethod
    def from_row(cls, row):
        return cls.from_wire({**dict(row), 'edge': json.loads(row['edge'])})


class SurfaceStore:
    schema = '''
        CREATE TABLE IF NOT EXISTS marks (
            job_id INTEGER NOT NULL REFERENCES sessions(job_id),
            sequence INTEGER NOT NULL,
            ticket_id INTEGER NOT NULL,
            receipt_id TEXT NOT NULL UNIQUE,
            revision_id INTEGER NOT NULL,
            position INTEGER NOT NULL,
            edge TEXT NOT NULL,
            color TEXT NOT NULL,
            PRIMARY KEY (job_id, sequence),
            UNIQUE (job_id, ticket_id)
        );
    '''

    def append(self, connection, session, ticket):
        sequence = connection.execute('''
            SELECT COALESCE(MAX(sequence), 0) + 1 FROM marks WHERE job_id = ?
        ''', (session.job_id,)).fetchone()[0]
        receipt_id = f'draw-{session.job_id}-{sequence}'
        step = ticket.step
        connection.execute('''
            INSERT INTO marks VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (session.job_id, sequence, ticket.ticket_id, receipt_id, ticket.revision_id,
              step.position, json.dumps(step.edge.wire()), step.color))
        return Mark(sequence, ticket.ticket_id, receipt_id, ticket.revision_id, step)

    def history(self, connection, session):
        rows = connection.execute('SELECT * FROM marks WHERE job_id = ? ORDER BY sequence',
                                  (session.job_id,))
        return tuple(Mark.from_row(row) for row in rows)


def project_surface(marks):
    return layers_by_edge(mark.step for mark in marks)
