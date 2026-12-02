import json

from cover_policy import cover_policy
from workshop_core import Problem, Unavailable, json_text, pending, request_json, signed

ORDER = 'cover-handover'


class CoverHandoverStore:
    schema = '''
        CREATE TABLE IF NOT EXISTS cover_handovers (
            handover_id TEXT PRIMARY KEY,
            job_id INTEGER NOT NULL REFERENCES jobs(job_id),
            sheet_id TEXT NOT NULL,
            cover_id TEXT NOT NULL,
            policy TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('pending', 'accepted')),
            document TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS cover_handover_by_job ON cover_handovers(job_id);
    '''

    def __init__(self, db):
        self.db = db
    def get(self, handover_id, connection=None):
        if connection is None:
            with self.db.transaction() as read:
                return self.get(handover_id, read)
        row = connection.execute('SELECT * FROM cover_handovers WHERE handover_id = ?',
                                 (handover_id,)).fetchone()
        return None if row is None else dict(row)

    def get_by_job(self, job_id, connection=None):
        if connection is None:
            with self.db.transaction() as read:
                return self.get_by_job(job_id, read)
        row = connection.execute('SELECT * FROM cover_handovers WHERE job_id = ?',
                                 (job_id,)).fetchone()
        return None if row is None else dict(row)

    def put_pending(self, job_id, sheet_id, handover_id, cover_id):
        document = {'status': 'pending', 'job_id': job_id, 'sheet_id': sheet_id,
                    'handover_id': handover_id, 'cover_id': cover_id, 'policy': cover_policy()}
        with self.db.transaction(write=True) as connection:
            connection.execute('''
                INSERT INTO cover_handovers(handover_id, job_id, sheet_id, cover_id, policy, state, document)
                VALUES (?, ?, ?, ?, ?, 'pending', ?) ON CONFLICT(handover_id) DO NOTHING
            ''', (handover_id, job_id, sheet_id, cover_id, cover_policy(), json_text(document)))
            return self.get(handover_id, connection)

    def accept(self, job_id, sheet_id, handover_id, cover_id, policy):
        document = {'status': 'accepted', 'job_id': job_id, 'sheet_id': sheet_id,
                    'handover_id': handover_id, 'cover_id': cover_id, 'policy': policy}
        with self.db.transaction(write=True) as connection:
            connection.execute('''
                INSERT INTO cover_handovers(handover_id, job_id, sheet_id, cover_id, policy, state, document)
                VALUES (?, ?, ?, ?, ?, 'accepted', ?)
                ON CONFLICT(handover_id) DO UPDATE SET
                    state = 'accepted', policy = excluded.policy, document = excluded.document
            ''', (handover_id, job_id, sheet_id, cover_id, policy, json_text(document)))
            return self.get(handover_id, connection)

    def discard(self, handover_id):
        with self.db.transaction(write=True) as connection:
            connection.execute('DELETE FROM cover_handovers WHERE handover_id = ? AND state = ?',
                               (handover_id, 'pending'))


class CoverClient:
    """Workshop-side link to the station's cover bookkeeping."""

    def __init__(self, station_url, key):
        self.station_url = station_url
        self.key = key

    def register(self, job_id, handover_id, cover_id):
        payload = {'job_id': job_id, 'handover_id': handover_id, 'cover_id': cover_id}
        try:
            return request_json(self.station_url, 'POST', '/internal/cover/handover',
                                data=signed(self.key, ORDER, payload))
        except Unavailable:
            return None

    def state(self, job_id):
        try:
            return request_json(self.station_url, 'GET', '/internal/cover/state',
                                query={'job_id': job_id})
        except Unavailable:
            return None

    def seal(self, job_id):
        try:
            request_json(self.station_url, 'POST', '/internal/cover/seal',
                         data=signed(self.key, 'cover-seal', {'job_id': job_id}))
        except Unavailable:
            return False
        return True


class CoverHandoverService:
    def __init__(self, db, store, client):
        self.store = store
        self.client = client

    def handover(self, job, handover_id, cover_id):
        stored = self.store.get(handover_id)
        if stored is not None:
            if (stored['job_id'], stored['cover_id']) != (job.job_id, cover_id):
                raise Problem(409, 'handover_parameter_conflict')
            if stored['state'] == 'accepted':
                return _accepted(stored)
            existing = stored
        else:
            other = self.store.get_by_job(job.job_id)
            if other is not None:
                if other['handover_id'] != handover_id or other['cover_id'] != cover_id:
                    raise Problem(409, 'handover_parameter_conflict')
                if other['state'] == 'accepted':
                    return _accepted(other)
                existing = other
            else:
                existing = None

        # Ask the station to accept the handover. It is the durable record, so a
        # retry after a lost reply or a workshop restart recovers the same result.
        view = self.client.register(job.job_id, handover_id, cover_id)
        if view is None:
            if existing is None:
                self.store.put_pending(job.job_id, job.sheet_id, handover_id, cover_id)
            return pending()
        if (view.get('job_id'), view.get('handover_id'), view.get('cover_id')) != (
                job.job_id, handover_id, cover_id):
            raise Problem(409, 'handover_parameter_conflict')
        accepted = self.store.accept(job.job_id, job.sheet_id, handover_id, cover_id, view['policy'])
        return _accepted(accepted)

    def seal_blocked(self, job):
        """True when a cover handover exists for this card but no actual take yet."""
        stored = self.store.get_by_job(job.job_id)
        if stored is None:
            return False
        if stored['state'] == 'pending':
            stored = self._recover(stored)
            if stored is None:
                return True
        state = self.client.state(job.job_id)
        return state is None or state.get('take') is None

    def recovered_take(self, job):
        """Return the station's actual-take receipt for this card, if any."""
        stored = self.store.get_by_job(job.job_id)
        if stored is None:
            return None
        if stored['state'] == 'pending':
            stored = self._recover(stored)
            if stored is None:
                return None
        state = self.client.state(job.job_id)
        if state is None or state.get('take') is None:
            return None
        take = state['take']
        if take.get('job_id') != job.job_id or take.get('handover_id') != stored['handover_id']:
            raise Problem(409, 'handover_conflict')
        return take

    def lookup(self, handover_id):
        stored = self.store.get(handover_id)
        if stored is None:
            raise Problem(404, 'unknown_handover')
        if stored['state'] == 'pending':
            stored = self._recover(stored)
            if stored is None:
                return pending()
        return self._with_take(stored)

    def _recover(self, stored):
        state = self.client.state(stored['job_id'])
        if state is None:
            return None
        handover = state.get('handover')
        if handover is None:
            return None
        if (handover.get('job_id'), handover.get('handover_id'), handover.get('cover_id')) != (
                stored['job_id'], stored['handover_id'], stored['cover_id']):
            return None
        return self.store.accept(stored['job_id'], stored['sheet_id'], stored['handover_id'],
                                 stored['cover_id'], handover['policy'])

    def _with_take(self, stored):
        state = self.client.state(stored['job_id'])
        if state is None:
            return pending()
        take = state.get('take')
        if take is None:
            return _accepted(stored)
        if take.get('job_id') != stored['job_id'] or take.get('handover_id') != stored['handover_id']:
            raise Problem(409, 'handover_conflict')
        return {**_accepted(stored), 'status': 'taken', 'take_receipt': take}


def _accepted(row):
    document = json.loads(row['document'])
    return {
        'status': 'accepted',
        'job_id': document['job_id'],
        'sheet_id': document['sheet_id'],
        'handover_id': document['handover_id'],
        'cover_id': document['cover_id'],
        'policy': document['policy'],
    }
