from collections import Counter
import json

from artwork.proof import layers_by_edge, layers_wire
from artwork.revisions import FrozenRevision
from cover_policy import cover_policy
from plotter.covers import CoverStore
from plotter.receipts import ReceiptStore
from plotter.sessions import SessionStore
from plotter.strokes import accept_draw
from plotter.surface import SurfaceStore, project_surface
from shop.jobs import Job
from shop.tickets import StepTicket
from workshop_core import (
    Database, JsonHandler, JsonServer, Problem, environment_key, json_text, key_value,
    pending, positive_id, query_id, run_server, service_parser, verified,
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


def _mount_receipt(mount):
    return {key: value for key, value in mount.items() if key != 'sequence'}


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
        self.covers = CoverStore()
        self.db.initialize(SessionStore.schema, SurfaceStore.schema, ReceiptStore.schema,
                           self.covers.schema, self.schema)
        self.routes = {
            ('POST', '/internal/mount'): self.mount_route,
            ('POST', '/draw'): self.draw_route,
            ('GET', '/receipt'): self.receipt_route,
            ('POST', '/internal/change'): self.change_route,
            ('GET', '/internal/decision'): self.decision_route,
            ('GET', '/view'): self.view_route,
            ('POST', '/cover/mount'): self.cover_mount_route,
            ('POST', '/cover/remove'): self.cover_remove_route,
            ('POST', '/cover/take'): self.cover_take_route,
            ('GET', '/cover/operation'): self.cover_operation_route,
            ('POST', '/internal/cover/handover'): self.register_cover_handover_route,
            ('POST', '/internal/cover/seal'): self.internal_cover_seal_route,
            ('GET', '/internal/cover/state'): self.internal_cover_state_route,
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

    # ----- cover mounting, removal and actual take -----

    def cover_operation(self, job_id, op_id):
        with self.db.transaction() as connection:
            self.sessions.get(connection, job_id)
            document = self.covers.operation(connection, job_id, op_id)
            if document is None:
                raise Problem(404, 'unknown_operation')
            return document

    def cover_mount(self, job_id, op_id, cover_id):
        with self.db.transaction(write=True) as connection:
            session = self.sessions.get(connection, job_id)
            prior = self.covers.mount_for_op(connection, job_id, op_id)
            if prior is not None:
                if prior['cover_id'] != cover_id:
                    raise Problem(409, 'cover_parameter_conflict')
                return json.loads(prior['document'])
            if self.covers.is_sealed(connection, job_id):
                raise Problem(409, 'card_sealed')
            if self.covers.take_for_job(connection, job_id) is not None:
                raise Problem(409, 'already_taken')
            handover = self.covers.handover_for_job(connection, job_id)
            if handover is not None and handover['cover_id'] != cover_id:
                raise Problem(409, 'wrong_cover')
            if self.covers.active_mount(connection, job_id) is not None:
                raise Problem(409, 'cover_already_mounted')
            return self.covers.mount(connection, job_id, session.sheet_id, op_id, cover_id)

    def cover_remove(self, job_id, op_id):
        with self.db.transaction(write=True) as connection:
            session = self.sessions.get(connection, job_id)
            prior = self.covers.removal_for_op(connection, job_id, op_id)
            if prior is not None:
                return json.loads(prior['document'])
            if self.covers.take_for_job(connection, job_id) is not None:
                raise Problem(409, 'already_taken')
            active = self.covers.active_mount_row(connection, job_id)
            if active is None:
                raise Problem(409, 'no_cover_mounted')
            if cover_policy() == 'locked':
                raise Problem(409, 'cover_locked')
            return self.covers.remove(connection, job_id, session.sheet_id, op_id,
                                      active['cover_id'], active['sequence'])

    def register_cover_handover(self, job_id, handover_id, cover_id):
        """Record an accepted cover handover at the station so the take can survive a shop outage."""
        with self.db.transaction(write=True) as connection:
            self.sessions.get(connection, job_id)
            registered = self.covers.handover_by_id(connection, handover_id)
            if registered is not None:
                if (registered['job_id'], registered['cover_id'], registered['policy']) != (
                        job_id, cover_id, cover_policy()):
                    raise Problem(409, 'handover_parameter_conflict')
                return self.handover_view(registered)
            stored = self.covers.handover_for_job(connection, job_id)
            if stored is not None:
                if stored['handover_id'] != handover_id or stored['cover_id'] != cover_id:
                    raise Problem(409, 'handover_parameter_conflict')
                return self.handover_view(stored)
            if self.covers.is_sealed(connection, job_id):
                raise Problem(409, 'card_sealed')
            active = self.covers.active_mount(connection, job_id)
            if active is None or active['cover_id'] != cover_id:
                raise Problem(409, 'cover_not_mounted')
            registered = self.covers.register_handover(connection, job_id, handover_id, cover_id,
                                                       cover_policy())
            return self.handover_view(registered)

    def register_cover_handover_route(self, args):
        data = verified(self.key, 'cover-handover', args)
        return self.register_cover_handover(positive_id(data.get('job_id')),
                                            key_value(data.get('handover_id')),
                                            key_value(data.get('cover_id')))

    @staticmethod
    def handover_view(row):
        record = CoverStore.handover_wire(row)
        return {
            'status': 'taken' if record['take_receipt'] is not None else 'accepted',
            'job_id': record['job_id'],
            'handover_id': record['handover_id'],
            'cover_id': record['cover_id'],
            'policy': record['policy'],
            'take_receipt': record['take_receipt'],
        }

    def cover_take(self, job_id, handover_id, op_id):
        with self.db.transaction(write=True) as connection:
            session = self.sessions.get(connection, job_id)
            prior = self.covers.take_for_op(connection, job_id, op_id)
            if prior is not None:
                original = json.loads(prior['document'])
                if original['handover_id'] != handover_id:
                    raise Problem(409, 'cover_parameter_conflict')
                return original
            if self.covers.take_for_job(connection, job_id) is not None:
                raise Problem(409, 'already_taken')
            stored = self.covers.handover_for_job(connection, job_id)
            if stored is None or stored['handover_id'] != handover_id:
                raise Problem(404, 'unknown_handover')
            cover_id = stored['cover_id']
            if cover_policy() == 'locked':
                active = self.covers.active_mount(connection, job_id)
                if active is None or active['cover_id'] != cover_id:
                    return pending()
            else:
                active = self.covers.active_mount(connection, job_id)
                if active is None:
                    return pending()
                if active['cover_id'] != cover_id:
                    raise Problem(409, 'wrong_cover')
            document = self.covers.take(connection, job_id, session.sheet_id, handover_id,
                                        cover_id, op_id, _mount_receipt(active))
            return document

    def internal_cover_seal(self, job_id):
        with self.db.transaction(write=True) as connection:
            self.sessions.get(connection, job_id)
            self.covers.seal(connection, job_id)
        return {'status': 'sealed'}

    def internal_cover_state(self, job_id):
        with self.db.transaction() as connection:
            self.sessions.get(connection, job_id)
            handover_row = self.covers.handover_for_job(connection, job_id)
            take_row = self.covers.take_for_job(connection, job_id)
            return {
                'job_id': job_id,
                'sealed': self.covers.is_sealed(connection, job_id),
                'mounted': self.covers.active_mount(connection, job_id),
                'handover': None if handover_row is None else CoverStore.handover_wire(handover_row),
                'take': None if take_row is None else json.loads(take_row['document']),
            }

    def cover_mount_route(self, args):
        return self.cover_mount(positive_id(args.get('job_id')), key_value(args.get('op_id')),
                                key_value(args.get('cover_id')))

    def cover_remove_route(self, args):
        return self.cover_remove(positive_id(args.get('job_id')), key_value(args.get('op_id')))

    def cover_take_route(self, args):
        return self.cover_take(positive_id(args.get('job_id')), key_value(args.get('handover_id')),
                               key_value(args.get('op_id')))

    def cover_operation_route(self, args):
        return self.cover_operation(query_id(args, 'job_id'), key_value(args.get('op_id')))

    def internal_cover_seal_route(self, args):
        data = verified(self.key, 'cover-seal', args)
        return self.internal_cover_seal(positive_id(data.get('job_id')))

    def internal_cover_state_route(self, args):
        return self.internal_cover_state(query_id(args, 'job_id'))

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
