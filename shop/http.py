from artwork.drafts import DraftStore
from artwork.revisions import RevisionStore
from delivery.covers import CoverClient, CoverHandoverService, CoverHandoverStore
from delivery.handover import seal_card
from delivery.lookup import read_card
from delivery.records import CardStore
from shop.dispatch import next_step
from shop.jobs import JobStore
from shop.sheets import SheetStore
from shop.tickets import TicketStore
from workshop_core import (
    Database, JsonHandler, JsonServer, Problem, Unavailable, environment_key, key_value,
    positive_id, query_id, request_json, run_server, service_parser, signed,
)


class Workshop:
    def __init__(self, db_path, key, station_url, cutover_url):
        self.db = Database(db_path)
        self.key = key
        self.station_url = station_url
        self.cutover_url = cutover_url
        self.drafts = DraftStore(self.db)
        self.revisions = RevisionStore(self.db, self.drafts)
        self.sheets = SheetStore()
        self.jobs = JobStore(self.db, self.revisions, self.sheets)
        self.tickets = TicketStore()
        self.cards = CardStore(self.db)
        self.cover_store = CoverHandoverStore(self.db)
        self.cover_client = CoverClient(station_url, key)
        self.cover = CoverHandoverService(self.db, self.cover_store, self.cover_client)
        self.db.initialize(DraftStore.schema, RevisionStore.schema, JobStore.schema,
                           SheetStore.schema, TicketStore.schema, CardStore.schema,
                           CoverHandoverStore.schema)
        self.routes = {
            ('POST', '/proof'): self.submit,
            ('GET', '/proof'): self.proof,
            ('GET', '/drafts'): self.list_drafts,
            ('POST', '/samples'): self.samples,
            ('POST', '/freeze'): self.freeze,
            ('GET', '/revision'): self.revision,
            ('POST', '/open'): self.open,
            ('GET', '/internal/job'): self.job_info,
            ('POST', '/internal/mount'): self.ensure_mount,
            ('POST', '/next'): self.next,
            ('POST', '/seal'): self.seal,
            ('GET', '/read'): self.read,
            ('POST', '/cover/handover'): self.cover_handover,
            ('GET', '/cover/handover'): self.cover_handover_lookup,
        }

    def submit(self, args):
        return self.drafts.submit(args.get('draft_key'), args.get('steps'))

    def proof(self, args):
        draft_key = key_value(args.get('draft_key'))
        version = query_id(args, 'version') if 'version' in args else None
        with self.db.transaction() as connection:
            return self.drafts.get_proof(connection, draft_key, version)

    def list_drafts(self, args):
        return {'drafts': self.drafts.list_current()}

    def samples(self, args):
        items = args.get('samples')
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise Problem(400, 'invalid_samples')
        result = {'created': [], 'retained': []}
        for item in items:
            draft_key = key_value(item.get('draft_key'))
            created = self.drafts.seed_if_missing(draft_key, item.get('steps'))
            result['created' if created else 'retained'].append(draft_key)
        return result

    def freeze(self, args):
        return self.revisions.freeze(key_value(args.get('draft_key')),
                                     positive_id(args.get('version'))).wire()

    def revision(self, args):
        with self.db.transaction() as connection:
            return self.revisions.get(connection, query_id(args, 'revision_id')).wire()

    def load_job(self, job_id):
        with self.db.transaction() as connection:
            return self.jobs.get(connection, job_id)

    def job_info(self, args):
        return self.load_job(query_id(args, 'job_id')).wire()

    def mount(self, job):
        with self.db.transaction() as connection:
            revision = self.revisions.get(connection, job.revision_id)
        payload = {'job': job.wire(), 'revision': revision.wire()}
        request_json(self.station_url, 'POST', '/internal/mount',
                     data=signed(self.key, 'mount', payload))

    def ensure_mount(self, args):
        job = self.load_job(positive_id(args.get('job_id')))
        self.mount(job)
        return job.wire()

    def open(self, args):
        job = self.jobs.open(positive_id(args.get('revision_id')), key_value(args.get('sheet_id')))
        mounted = True
        try:
            self.mount(job)
        except Unavailable:
            mounted = False
        return {**job.wire(), 'mounted': mounted}

    def station_view(self, job):
        query = {'job_id': job.job_id}
        try:
            return request_json(self.station_url, 'GET', '/view', query=query)
        except Problem as exc:
            if exc.code != 'unknown_session':
                raise
        self.mount(job)
        return request_json(self.station_url, 'GET', '/view', query=query)

    def change_gate(self, job):
        try:
            return request_json(self.cutover_url, 'GET', '/internal/gate', query={'job_id': job.job_id})
        except Unavailable:
            return {'pending': True}

    def gated_view(self, job):
        gate = self.change_gate(job)
        while not gate['pending']:
            view = self.station_view(job)
            gate = self.change_gate(job)
            if not gate['pending'] and gate['active_change_id'] == view['active_change_id']:
                return view
        return None

    def next(self, args):
        job = self.load_job(positive_id(args.get('job_id')))
        return next_step(self.db, self.tickets, self.key, job, self.gated_view(job)).wire()

    def seal(self, args):
        job = self.load_job(positive_id(args.get('job_id')))
        return seal_card(self.db, self.cards, self.revisions, job, self.gated_view, self.cover)

    def read(self, args):
        return read_card(self.cards, query_id(args, 'number')).wire()

    def cover_handover(self, args):
        job = self.load_job(positive_id(args.get('job_id')))
        return self.cover.handover(job, key_value(args.get('handover_id')),
                                   key_value(args.get('cover_id')))

    def cover_handover_lookup(self, args):
        return self.cover.lookup(key_value(args.get('handover_id')))


class WorkshopHandler(JsonHandler):
    pass


def serve_workshop(db_path, key, station_url, cutover_url, port=0):
    return JsonServer(WorkshopHandler, Workshop(db_path, key, station_url, cutover_url), port)


def main():
    parser = service_parser('工坊入口')
    parser.add_argument('--station', required=True)
    parser.add_argument('--cutover', required=True)
    args = parser.parse_args()
    run_server(serve_workshop(args.db, environment_key(parser), args.station, args.cutover, args.port))


if __name__ == '__main__':
    main()
