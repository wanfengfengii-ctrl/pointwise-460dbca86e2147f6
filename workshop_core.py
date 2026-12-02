import argparse
from contextlib import closing, contextmanager
import hashlib
import hmac
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sqlite3
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener


class Problem(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


class Unavailable(Exception):
    pass


class Reply:
    """A route result that carries an explicit HTTP status (for 202 pending)."""

    def __init__(self, status, body):
        self.status = status
        self.body = body


def pending():
    return Reply(202, {'status': 'pending'})


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def key_value(value):
    if not isinstance(value, str) or not value.strip():
        raise Problem(400, 'invalid_key')
    return value


def positive_id(value):
    if type(value) is not int or value < 1:
        raise Problem(400, 'invalid_id')
    return value


def query_id(params, name):
    try:
        return positive_id(int(params.get(name, '')))
    except (TypeError, ValueError):
        raise Problem(400, 'invalid_id') from None


def signed(secret, purpose, payload):
    message = json_text([purpose, payload]).encode('utf-8')
    signature = hmac.new(secret, message, hashlib.sha256).hexdigest()
    return {'payload': payload, 'signature': signature}


def verified(secret, purpose, envelope):
    if not isinstance(envelope, dict):
        raise Problem(400, 'invalid_envelope')
    payload = envelope.get('payload')
    signature = envelope.get('signature')
    if not isinstance(payload, dict) or not isinstance(signature, str):
        raise Problem(400, 'invalid_envelope')
    expected = signed(secret, purpose, payload)['signature']
    if not hmac.compare_digest(signature.encode('utf-8'), expected.encode('ascii')):
        raise Problem(403, 'invalid_signature')
    return payload


class Database:
    def __init__(self, path):
        self.path = path

    def connect(self):
        connection = sqlite3.connect(self.path, timeout=8, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys = ON')
        return connection

    def initialize(self, *schemas):
        script = '\n'.join(('BEGIN IMMEDIATE;', *schemas, 'COMMIT;'))
        with closing(self.connect()) as connection:
            connection.executescript(script)

    @contextmanager
    def transaction(self, *, write=False):
        with closing(self.connect()) as connection, connection:
            connection.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield connection


class JsonHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        self.handle_json('GET')

    def do_POST(self):
        self.handle_json('POST')

    def read_json(self):
        length = int(self.headers.get('Content-Length', '0'))
        if length <= 0:
            raise ValueError('missing JSON document')
        result = json.loads(self.rfile.read(length))
        if not isinstance(result, dict):
            raise ValueError('JSON object required')
        return result

    def handle_json(self, method):
        url = urlsplit(self.path)
        try:
            if method == 'GET':
                values = parse_qs(url.query, keep_blank_values=True)
                if any(len(value) != 1 for value in values.values()):
                    raise ValueError('repeated query parameter')
                args = {key: value[0] for key, value in values.items()}
            else:
                args = self.read_json()
        except (ValueError, UnicodeError):
            self.send_json(400, {'error': 'invalid_request'})
            return

        try:
            result = self.route(method, url.path, args)
        except Problem as exc:
            self.send_json(exc.status, {'error': exc.code})
        except Unavailable:
            self.send_json(503, {'error': 'upstream_unavailable'})
        else:
            if result is None:
                self.close_connection = True
                return
            if isinstance(result, Reply):
                self.send_json(result.status, result.body)
                return
            self.send_json(200, result)

    def send_json(self, status, result):
        body = json_text(result).encode('utf-8')
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def route(self, method, path, args):
        handler = self.server.app.routes.get((method, path))
        if handler is None:
            raise Problem(404, 'unknown_route')
        return handler(args)


class JsonServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, handler, app, port=0):
        self.app = app
        super().__init__(('127.0.0.1', port), handler)

    @property
    def url(self):
        return f'http://127.0.0.1:{self.server_port}'


def request_json(base, method, path, *, data=None, query=None, timeout=6):
    url = base.rstrip('/') + path
    if query:
        url += '?' + urlencode(query)
    body = None if data is None else json_text(data).encode('utf-8')
    request = Request(url, body, {'Content-Type': 'application/json'}, method=method)
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            result = json.loads(response.read())
        if not isinstance(result, dict):
            raise Unavailable('invalid upstream response')
        return result
    except HTTPError as exc:
        with exc:
            if exc.code >= 500:
                raise Unavailable('upstream HTTP error') from exc
            try:
                error = json.loads(exc.read())['error']
            except (ValueError, KeyError, TypeError, OSError, HTTPException):
                raise Unavailable('invalid upstream error') from exc
        raise Problem(exc.code, error) from exc
    except (OSError, HTTPException, ValueError) as exc:
        raise Unavailable('upstream response unavailable') from exc


def service_parser(description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', type=int, required=True)
    return parser


def environment_key(parser):
    value = os.environ.get('PRINTSHOP_KEY')
    if not value:
        parser.error('set PRINTSHOP_KEY before starting the service')
    return value.encode('utf-8')


def run_server(server):
    with server:
        print(server.url, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


@contextmanager
def running(server):
    with server:
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join()
