from dataclasses import dataclass

from plotter.surface import Mark


@dataclass(frozen=True)
class Receipt:
    job_id: int
    sheet_id: str
    mark: Mark

    def wire(self):
        return {'job_id': self.job_id, 'sheet_id': self.sheet_id, **self.mark.wire()}


class ReceiptStore:
    schema = '''
        CREATE TABLE IF NOT EXISTS receipts (
            job_id INTEGER NOT NULL,
            ticket_id INTEGER NOT NULL,
            sequence INTEGER NOT NULL,
            PRIMARY KEY (job_id, ticket_id),
            FOREIGN KEY (job_id, sequence) REFERENCES marks(job_id, sequence)
        );
    '''

    def lookup(self, connection, session, ticket_id):
        row = connection.execute('''
            SELECT marks.* FROM receipts
            JOIN marks ON marks.job_id = receipts.job_id AND marks.sequence = receipts.sequence
            WHERE receipts.job_id = ? AND receipts.ticket_id = ?
        ''', (session.job_id, ticket_id)).fetchone()
        if row is None:
            return None
        return Receipt(session.job_id, session.sheet_id, Mark.from_row(row))

    def remember(self, connection, session, mark):
        connection.execute('INSERT INTO receipts VALUES (?, ?, ?)',
                           (session.job_id, mark.ticket_id, mark.sequence))
        return Receipt(session.job_id, session.sheet_id, mark)
