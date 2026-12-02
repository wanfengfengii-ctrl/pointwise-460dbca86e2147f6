from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
import unittest

from cutover.requests import serve_cutover
from plotter.station import serve_station
from shop.http import serve_workshop
from workshop_core import JsonHandler, JsonServer, Problem, json_text, request_json, running


E = [[0, 0], [1, 0]]
F = [[0, 0], [0, 1]]
G = [[1, 0], [1, 1]]


def step(edge, color):
    return {'edge': edge, 'color': color}


def identity(entries):
    return [[item['revision_id'], item['position'], item['edge'], item['color']] for item in entries]


def report(case_id, given, expected, actual, downstream_expected, downstream_actual, paths, oracle):
    print('POINTWISE_SCENARIO ' + json_text({
        'case_id': case_id, 'input': given, 'expected': expected, 'actual': actual,
        'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
        'code_paths': paths, 'oracle': oracle,
    }))


@dataclass
class Rule:
    action: str
    reached: Event = field(default_factory=Event)
    release: Event = field(default_factory=Event)

    def apply(self):
        self.reached.set()
        if self.action == 'drop':
            return True
        if not self.release.wait(5):
            raise Problem(504, 'relay_release_timeout')
        return False


class Relay:
    def __init__(self, upstream):
        self.upstream = upstream
        self.lock = Lock()
        self.rules = {}
        self.blocked = set()
        self.forwarded = []

    def arm(self, method, path, phase, action):
        rule = Rule(action)
        with self.lock:
            self.rules[method, path, phase] = rule
        return rule

    def block(self, method, path):
        with self.lock:
            self.blocked.add((method, path))

    def unblock(self, method, path):
        with self.lock:
            self.blocked.discard((method, path))

    def take_rule(self, method, path, phase):
        with self.lock:
            return self.rules.pop((method, path, phase), None)

    def permits(self, method, path):
        with self.lock:
            return (method, path) not in self.blocked

    def forward(self, method, path, args):
        with self.lock:
            self.forwarded.append((method, path))
        if method == 'GET':
            return request_json(self.upstream, method, path, query=args)
        return request_json(self.upstream, method, path, data=args)

    def calls(self, method, path):
        with self.lock:
            return self.forwarded.count((method, path))


class RelayHandler(JsonHandler):
    def route(self, method, path, args):
        relay = self.server.app
        if not relay.permits(method, path):
            return None
        before = relay.take_rule(method, path, 'before')
        if before is not None and before.apply():
            return None
        result = relay.forward(method, path, args)
        after = relay.take_rule(method, path, 'after')
        if after is not None and after.apply():
            return None
        return result


class LiveCase(unittest.TestCase):
    def setUp(self):
        self.cluster = ExitStack()
        self.addCleanup(self.cluster.close)
        self.root = Path(self.cluster.enter_context(TemporaryDirectory(prefix='printshop-test-')))
        self.key = b'printshop-local-regression-key'
        self.station = self.cluster.enter_context(running(serve_station(self.root / 'station.sqlite', self.key)))
        self.relay = Relay(self.station.url)
        self.link = self.cluster.enter_context(running(JsonServer(RelayHandler, self.relay)))

        self.workshop_stack = self.cluster.enter_context(ExitStack())
        self.cutover_stack = self.cluster.enter_context(ExitStack())
        provisional = self.create_workshop('')
        self.cluster.callback(provisional.server_close)
        self.workshop = provisional
        self.cutover = self.cutover_stack.enter_context(running(self.create_cutover()))
        provisional.app.cutover_url = self.cutover.url
        self.workshop_stack.enter_context(running(provisional))

    def create_workshop(self, cutover_url, port=0):
        return serve_workshop(self.root / 'workshop.sqlite', self.key, self.station.url, cutover_url, port)

    def create_cutover(self, port=0):
        return serve_cutover(self.root / 'cutover.sqlite', self.key, self.workshop.url, self.link.url, port)

    def restart_workshop(self):
        port = self.workshop.server_port
        self.workshop_stack.close()
        self.workshop = self.workshop_stack.enter_context(running(self.create_workshop(self.cutover.url, port)))

    def restart_cutover(self):
        port = self.cutover.server_port
        self.cutover_stack.close()
        self.cutover = self.cutover_stack.enter_context(running(self.create_cutover(port)))

    def assert_problem(self, status, code, call, *args, **kwargs):
        with self.assertRaises(Problem) as error:
            call(*args, **kwargs)
        self.assertEqual((status, code), (error.exception.status, error.exception.code))

    def workshop_post(self, path, **data):
        return request_json(self.workshop.url, 'POST', path, data=data)

    def workshop_get(self, path, **query):
        return request_json(self.workshop.url, 'GET', path, query=query)

    def freeze(self, draft_key, steps):
        proof = self.workshop_post('/proof', draft_key=draft_key, steps=steps)
        return self.workshop_post('/freeze', draft_key=draft_key, version=proof['version'])['revision_id']

    def open_job(self, revision_id, sheet_id='paper-one'):
        return self.workshop_post('/open', revision_id=revision_id, sheet_id=sheet_id)['job_id']

    def next(self, job_id):
        return self.workshop_post('/next', job_id=job_id)

    def ticket(self, job_id):
        result = self.next(job_id)
        self.assertEqual('issued', result['status'])
        return result['ticket']

    def draw(self, job_id, ticket, *, relay=False):
        address = self.link.url if relay else self.station.url
        return request_json(address, 'POST', '/draw', data={'job_id': job_id, 'ticket': ticket})

    def view(self, job_id):
        return request_json(self.station.url, 'GET', '/view', query={'job_id': job_id})

    def receipt(self, job_id, ticket):
        ticket_id = ticket['payload']['ticket_id']
        return request_json(self.station.url, 'GET', '/receipt', query={'job_id': job_id, 'ticket_id': ticket_id})

    def seal(self, job_id):
        return self.workshop_post('/seal', job_id=job_id)

    def change(self, change_id, job_id, target_revision_id):
        return request_json(self.cutover.url, 'POST', '/change', data={
            'change_id': change_id, 'job_id': job_id, 'target_revision_id': target_revision_id,
        })

    def status(self, change_id):
        return request_json(self.cutover.url, 'GET', '/change_status', query={'change_id': change_id})

    def station_decision(self, change_id):
        return request_json(self.station.url, 'GET', '/internal/decision', query={'change_id': change_id})
