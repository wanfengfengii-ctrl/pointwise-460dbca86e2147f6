from collections import Counter
import json

from artwork.proof import layers_by_edge, layers_wire
from artwork.revisions import FrozenRevision
from plotter.receipts import ReceiptStore
from plotter.sessions import SessionStore
from plotter.strokes import accept_draw
from plotter.surface import SurfaceStore, project_surface
from shop.jobs import Job
from shop.tickets import StepTicket
from workshop_core import (
    Database, JsonHandler, JsonServer, Problem, environment_key, json_text, key_value,
    positive_id, query_id, run_server, service_parser, verified,
)


def remaining_layers(actual, desired_steps):
    desired = layers_by_edge(desired_steps)
    for edge, colors in actual.items():
        if desired.get(edge, [])[:len(colors)] != colors:
            return None
    occurrences = Counter()
    remaining = []
    for step in desired_steps:
        occurrences[step.edge] += 1
        if occurrences[step.edge] > len(actual.get(step.edge, ())):
            remaining.append(step)
    return remaining


class StationService:
    schema = '''
        CREATE TABLE IF NOT EXISTS station_decisions (
            change_id TEXT PRIMARY KEY,
            job_id INTEGER NOT NULL REFERENCES sessions(job_id),
            document TEXT NOT NULL
        );
    '''

    def __init__(self, db_path, key):
        self.db = Database(db_path)
        self.key = key
        self.sessions = SessionStore()
        self.surface = SurfaceStore()
        self.receipts = ReceiptStore()
        self.db.initialize(SessionStore.schema, SurfaceStore.schema, ReceiptStore.schema, self.schema)
        self.routes = {
            ('POST', '/internal/mount'): self.mount_route,
            ('POST', '/draw'): self.draw_route,
            ('GET', '/receipt'): self.receipt_route,
            ('POST', '/internal/change'): self.change_route,
            ('GET', '/internal/decision'): self.decision_route,
            ('GET', '/view'): self.view_route,
        }

    def mount(self, job, revision):
        with self.db.transaction(write=True) as connection:
            session = self.sessions.mount(connection, job, revision)
            return {'job_id': session.job_id, 'sheet_id': session.sheet_id,
                    'initial_revision_id': session.initial_revision_id}

    def draw(self, job_id, ticket):
        with self.db.transaction(write=True) as connection:
            session = self.sessions.get(connection, job_id)
            receipt = accept_draw(connection, self.sessions, self.surface, self.receipts, session, ticket)
            return receipt.wire()

    def receipt(self, job_id, ticket_id):
        with self.db.transaction() as connection:
            session = self.sessions.get(connection, job_id)
            original = self.receipts.lookup(connection, session, ticket_id)
            if original is None:
                raise Problem(404, 'unknown_receipt')
            return original.wire()

    @staticmethod
    def stored_decision(connection, change_id):
        row = connection.execute('SELECT document FROM station_decisions WHERE change_id = ?',
                                 (change_id,)).fetchone()
        return None if row is None else json.loads(row['document'])

    def change(self, change_id, job_id, sheet_id, target):
        identity = {'change_id': change_id, 'job_id': job_id, 'sheet_id': sheet_id,
                    'target_revision_id': target.revision_id}
        with self.db.transaction(write=True) as connection:
            prior = self.stored_decision(connection, change_id)
            if prior is not None:
                if any(prior[field] != value for field, value in identity.items()):
                    raise Problem(409, 'change_parameter_conflict')
                return prior
            session = self.sessions.get(connection, job_id)
            if session.sheet_id != sheet_id:
                raise Problem(409, 'wrong_sheet')

            # Draw uses the same writer boundary as this paper check and plan update.
            reason = None
            if session.next_step is None:
                reason = 'job_complete'
            else:
                actual = project_surface(self.surface.history(connection, session))
                remaining = remaining_layers(actual, target.steps)
                if remaining is None:
                    reason = 'incompatible_surface'
                else:
                    self.sessions.activate(connection, session, change_id, target.revision_id, remaining)

            decision = {**identity, 'status': 'accepted' if reason is None else 'rejected', 'reason': reason}
            connection.execute('INSERT INTO station_decisions VALUES (?, ?, ?)',
                               (change_id, job_id, json_text(decision)))
            return decision

    def decision(self, change_id):
        with self.db.transaction() as connection:
            result = self.stored_decision(connection, change_id)
            if result is None:
                raise Problem(404, 'unknown_change')
            return result

    def view(self, job_id):
        with self.db.transaction() as connection:
            session = self.sessions.get(connection, job_id)
            history = self.surface.history(connection, session)
            step = session.next_step
            return {
                'job_id': job_id,
                'sheet_id': session.sheet_id,
                'revision_id': session.revision_id,
                'generation': session.generation,
                'active_change_id': session.active_change_id,
                'next_step': step.wire() if step is not None else None,
                'marks': [mark.wire() for mark in history],
                'layers': layers_wire(project_surface(history)),
            }

    def mount_route(self, args):
        data = verified(self.key, 'mount', args)
        return self.mount(Job.from_wire(data.get('job')), FrozenRevision.from_wire(data.get('revision')))

    def draw_route(self, args):
        job_id = positive_id(args.get('job_id'))
        payload = verified(self.key, 'draw-ticket', args.get('ticket'))
        return self.draw(job_id, StepTicket.from_wire(payload))

    def receipt_route(self, args):
        return self.receipt(query_id(args, 'job_id'), query_id(args, 'ticket_id'))

    def change_route(self, args):
        data = verified(self.key, 'cutover', args)
        return self.change(key_value(data.get('change_id')), positive_id(data.get('job_id')),
                           key_value(data.get('sheet_id')), FrozenRevision.from_wire(data.get('target')))

    def decision_route(self, args):
        return self.decision(key_value(args.get('change_id')))

    def view_route(self, args):
        return self.view(query_id(args, 'job_id'))


class StationHandler(JsonHandler):
    pass


def serve_station(db_path, key, port=0):
    return JsonServer(StationHandler, StationService(db_path, key), port)


def main():
    parser = service_parser('描线台')
    args = parser.parse_args()
    run_server(serve_station(args.db, environment_key(parser), args.port))


if __name__ == '__main__':
    main()
