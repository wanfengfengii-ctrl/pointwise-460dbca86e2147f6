import json

from workshop_core import Problem, json_text


class CoverStore:
    schema = '''
        CREATE TABLE IF NOT EXISTS cover_mounts (
            job_id INTEGER NOT NULL,
            sequence INTEGER NOT NULL,
            op_id TEXT NOT NULL,
            cover_id TEXT NOT NULL,
            active INTEGER NOT NULL,
            document TEXT NOT NULL,
            PRIMARY KEY (job_id, sequence),
            UNIQUE (job_id, op_id)
        );
        CREATE TABLE IF NOT EXISTS cover_removals (
            job_id INTEGER NOT NULL,
            op_id TEXT NOT NULL,
            mount_sequence INTEGER NOT NULL,
            document TEXT NOT NULL,
            PRIMARY KEY (job_id, op_id)
        );
        CREATE TABLE IF NOT EXISTS cover_takes (
            job_id INTEGER NOT NULL,
            op_id TEXT NOT NULL,
            handover_id TEXT NOT NULL,
            document TEXT NOT NULL,
            PRIMARY KEY (job_id, op_id),
            UNIQUE (job_id)
        );
        CREATE TABLE IF NOT EXISTS cover_handovers (
            job_id INTEGER PRIMARY KEY,
            handover_id TEXT NOT NULL UNIQUE,
            cover_id TEXT NOT NULL,
            policy TEXT NOT NULL,
            take_receipt TEXT
        );
        CREATE TABLE IF NOT EXISTS sealed_jobs (
            job_id INTEGER PRIMARY KEY
        );
    '''

    @staticmethod
    def _document(row):
        return None if row is None else json.loads(row['document'])

    # ----- mounts -----

    def mount_for_op(self, connection, job_id, op_id):
        return connection.execute('''
            SELECT * FROM cover_mounts WHERE job_id = ? AND op_id = ?
        ''', (job_id, op_id)).fetchone()

    def active_mount_row(self, connection, job_id):
        return connection.execute('''
            SELECT * FROM cover_mounts WHERE job_id = ? AND active = 1 ORDER BY sequence DESC LIMIT 1
        ''', (job_id,)).fetchone()

    def active_mount(self, connection, job_id):
        row = self.active_mount_row(connection, job_id)
        if row is None:
            return None
        return {**json.loads(row['document']), 'sequence': row['sequence']}

    def next_sequence(self, connection, job_id):
        return connection.execute('''
            SELECT COALESCE(MAX(sequence), 0) + 1 FROM cover_mounts WHERE job_id = ?
        ''', (job_id,)).fetchone()[0]

    def mount(self, connection, job_id, sheet_id, op_id, cover_id):
        sequence = self.next_sequence(connection, job_id)
        document = {'status': 'mounted', 'job_id': job_id, 'sheet_id': sheet_id,
                    'cover_id': cover_id, 'op_id': op_id}
        connection.execute('''
            INSERT INTO cover_mounts(job_id, sequence, op_id, cover_id, active, document)
            VALUES (?, ?, ?, ?, 1, ?)
        ''', (job_id, sequence, op_id, cover_id, json_text(document)))
        return document

    def deactivate_active(self, connection, job_id):
        connection.execute('UPDATE cover_mounts SET active = 0 WHERE job_id = ? AND active = 1', (job_id,))

    # ----- removals -----

    def removal_for_op(self, connection, job_id, op_id):
        return connection.execute('''
            SELECT * FROM cover_removals WHERE job_id = ? AND op_id = ?
        ''', (job_id, op_id)).fetchone()

    def remove(self, connection, job_id, sheet_id, op_id, cover_id, mount_sequence):
        document = {'status': 'removed', 'job_id': job_id, 'sheet_id': sheet_id,
                    'cover_id': cover_id, 'op_id': op_id}
        self.deactivate_active(connection, job_id)
        connection.execute('''
            INSERT INTO cover_removals(job_id, op_id, mount_sequence, document)
            VALUES (?, ?, ?, ?)
        ''', (job_id, op_id, mount_sequence, json_text(document)))
        return document

    # ----- handovers (accepted at the station so a take can proceed while the shop is down) -----

    def handover_for_job(self, connection, job_id):
        return connection.execute('SELECT * FROM cover_handovers WHERE job_id = ?', (job_id,)).fetchone()

    def handover_by_id(self, connection, handover_id):
        return connection.execute('SELECT * FROM cover_handovers WHERE handover_id = ?',
                                  (handover_id,)).fetchone()

    @staticmethod
    def handover_wire(row):
        return {
            'job_id': row['job_id'],
            'handover_id': row['handover_id'],
            'cover_id': row['cover_id'],
            'policy': row['policy'],
            'take_receipt': None if row['take_receipt'] is None else json.loads(row['take_receipt']),
        }

    def register_handover(self, connection, job_id, handover_id, cover_id, policy):
        connection.execute('''
            INSERT INTO cover_handovers(job_id, handover_id, cover_id, policy, take_receipt)
            VALUES (?, ?, ?, ?, NULL) ON CONFLICT(handover_id) DO NOTHING
        ''', (job_id, handover_id, cover_id, policy))
        return self.handover_by_id(connection, handover_id)

    # ----- takes -----

    def take_for_op(self, connection, job_id, op_id):
        return connection.execute('''
            SELECT * FROM cover_takes WHERE job_id = ? AND op_id = ?
        ''', (job_id, op_id)).fetchone()

    def take_for_job(self, connection, job_id):
        return connection.execute('SELECT * FROM cover_takes WHERE job_id = ?', (job_id,)).fetchone()

    def take(self, connection, job_id, sheet_id, handover_id, cover_id, op_id, mount_receipt):
        document = {'status': 'taken', 'job_id': job_id, 'sheet_id': sheet_id,
                    'handover_id': handover_id, 'cover_id': cover_id, 'op_id': op_id,
                    'mount_receipt': mount_receipt}
        connection.execute('''
            INSERT INTO cover_takes(job_id, op_id, handover_id, document)
            VALUES (?, ?, ?, ?)
        ''', (job_id, op_id, handover_id, json_text(document)))
        connection.execute('UPDATE cover_handovers SET take_receipt = ? WHERE job_id = ?',
                           (json_text(document), job_id))
        return document

    # ----- sealed marker -----

    def is_sealed(self, connection, job_id):
        return connection.execute('SELECT 1 FROM sealed_jobs WHERE job_id = ?', (job_id,)).fetchone() is not None

    def seal(self, connection, job_id):
        connection.execute('INSERT INTO sealed_jobs(job_id) VALUES (?) ON CONFLICT(job_id) DO NOTHING',
                           (job_id,))

    # ----- operation lookup -----

    def operation(self, connection, job_id, op_id):
        for table, name in (('cover_mounts', 'mount'), ('cover_removals', 'removal'),
                            ('cover_takes', 'take')):
            row = connection.execute(f'SELECT document FROM {table} WHERE job_id = ? AND op_id = ?',
                                     (job_id, op_id)).fetchone()
            if row is not None:
                return json.loads(row['document'])
        return None
