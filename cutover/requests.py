from dataclasses import dataclass
import json

from artwork.revisions import FrozenRevision
from cutover.handoff import StationChangeClient
from cutover.status import DecisionStore, resolve_status
from cutover.targets import TargetBinding, resolve_target
from workshop_core import (
    Database, JsonHandler, JsonServer, Problem, Unavailable, environment_key, json_text,
    key_value, positive_id, query_id, run_server, service_parser,
)


@dataclass(frozen=True)
class ChangeRequest:
    change_id: str
    binding: TargetBinding

    @classmethod
    def from_row(cls, row):
        target = FrozenRevision.from_wire(json.loads(row['target']))
        return cls(row['change_id'], TargetBinding(row['job_id'], row['sheet_id'], target))

    def check_parameters(self, job_id, target_revision_id):
        if (self.binding.job_id, self.binding.target_revision_id) != (job_id, target_revision_id):
            raise Problem(409, 'change_parameter_conflict')


class ChangeService:
    schema = '''
        CREATE TABLE IF NOT EXISTS change_requests (
            arrival INTEGER PRIMARY KEY,
            change_id TEXT NOT NULL UNIQUE,
            job_id INTEGER NOT NULL,
            sheet_id TEXT NOT NULL,
            target TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS changes_by_job ON change_requests(job_id, arrival);
    '''

    def __init__(self, db_path, key, workshop_url, station_url):
        self.db = Database(db_path)
        self.workshop_url = workshop_url
        self.station_url = station_url
        self.decisions = DecisionStore(self.db)
        self.station = StationChangeClient(station_url, key)
        self.db.initialize(self.schema, DecisionStore.schema)
        self.routes = {
            ('POST', '/change'): self.change_route,
            ('GET', '/change_status'): self.status_route,
            ('GET', '/internal/gate'): self.gate_route,
        }

    @staticmethod
    def find(connection, change_id):
        row = connection.execute('SELECT * FROM change_requests WHERE change_id = ?', (change_id,)).fetchone()
        return None if row is None else ChangeRequest.from_row(row)

    @staticmethod
    def pending_for(connection, job_id):
        row = connection.execute('''
            SELECT change_requests.* FROM change_requests
            LEFT JOIN decisions USING (change_id) WHERE job_id = ? AND decisions.change_id IS NULL
            ORDER BY arrival LIMIT 1
        ''', (job_id,)).fetchone()
        return None if row is None else ChangeRequest.from_row(row)

    def get(self, change_id):
        with self.db.transaction() as connection:
            return self.find(connection, change_id)

    def register(self, change_id, binding):
        with self.db.transaction(write=True) as connection:
            stored = self.find(connection, change_id)
            if stored is not None:
                stored.check_parameters(binding.job_id, binding.target_revision_id)
                return stored
            if self.pending_for(connection, binding.job_id) is not None:
                raise Problem(409, 'change_in_progress')
            connection.execute('''
                INSERT INTO change_requests(change_id, job_id, sheet_id, target) VALUES (?, ?, ?, ?)
            ''', (change_id, binding.job_id, binding.sheet_id, json_text(binding.target.wire())))
            return ChangeRequest(change_id, binding)

    def recover(self, request):
        known = self.decisions.get(request.change_id)
        if known is not None:
            return known
        return resolve_status(self.decisions, request, self.station.lookup(request.change_id))

    def change(self, change_id, job_id, target_revision_id):
        request = self.get(change_id)
        if request is None:
            try:
                binding = resolve_target(self.workshop_url, self.station_url, job_id, target_revision_id)
            except (Problem, Unavailable):
                request = self.get(change_id)
                if request is None:
                    raise
            else:
                request = self.register(change_id, binding)
        request.check_parameters(job_id, target_revision_id)
        known = self.recover(request)
        if known.status != 'pending':
            return known
        return resolve_status(self.decisions, request, self.station.submit(request))

    def change_status(self, change_id):
        request = self.get(change_id)
        if request is None:
            raise Problem(404, 'unknown_change')
        return self.recover(request)

    def gate(self, job_id):
        with self.db.transaction() as connection:
            pending = self.pending_for(connection, job_id)
        if pending is not None:
            self.recover(pending)
        with self.db.transaction() as connection:
            pending = self.pending_for(connection, job_id)
            active = connection.execute('''
                SELECT change_requests.change_id FROM change_requests JOIN decisions USING (change_id)
                WHERE job_id = ? AND status = 'accepted' ORDER BY arrival DESC LIMIT 1
            ''', (job_id,)).fetchone()
            return {'pending': pending is not None, 'active_change_id': active[0] if active else None}

    def change_route(self, args):
        return self.change(key_value(args.get('change_id')), positive_id(args.get('job_id')),
                           positive_id(args.get('target_revision_id'))).wire()

    def status_route(self, args):
        return self.change_status(key_value(args.get('change_id'))).wire()

    def gate_route(self, args):
        return self.gate(query_id(args, 'job_id'))


class CutoverHandler(JsonHandler):
    pass


def serve_cutover(db_path, key, workshop_url, station_url, port=0):
    return JsonServer(CutoverHandler, ChangeService(db_path, key, workshop_url, station_url), port)


def main():
    parser = service_parser('换稿服务')
    parser.add_argument('--workshop', required=True)
    parser.add_argument('--station', required=True)
    args = parser.parse_args()
    run_server(serve_cutover(args.db, environment_key(parser), args.workshop, args.station, args.port))


if __name__ == '__main__':
    main()
