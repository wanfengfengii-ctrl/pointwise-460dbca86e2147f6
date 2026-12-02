import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from cutover.requests import serve_cutover
from plotter.station import serve_station
from shop.http import serve_workshop
from tests.support import E, LiveCase, Relay, RelayHandler, step
from workshop_core import JsonServer, json_text, run_server, running


PAPER = "P"
ORIGINAL_COVER = "X"
LOOKALIKE_COVER = "Y"
BLUE_STEPS = [step(E, "蓝")]


def http_json(base, method, path, *, data=None, query=None):
    url = base.rstrip("/") + path
    if query:
        url += "?" + urlencode(query)
    body = None if data is None else json_text(data).encode("utf-8")
    request = Request(url, body, {"Content-Type": "application/json"}, method=method)
    opener = build_opener(ProxyHandler({}))
    try:
        response = opener.open(request, timeout=6)
    except HTTPError as exc:
        response = exc
    with response:
        return response.status, json.load(response)


class CoverCase(LiveCase):
    def create_workshop(self, cutover_url, port=0):
        return serve_workshop(self.root / "workshop.sqlite", self.key, self.link.url, cutover_url, port)

    def blue_card(self):
        revision = self.freeze("cover-sample", BLUE_STEPS)
        job_id = self.open_job(revision, PAPER)
        receipt = self.draw(job_id, self.ticket(job_id))
        self.assertEqual({"status": "complete"}, self.next(job_id))
        return job_id, receipt

    def restart_station(self):
        port = self.station.server_port
        self.station.shutdown()
        self.station.server_close()
        self.station = self.cluster.enter_context(
            running(serve_station(self.root / "station.sqlite", self.key, port)))

    def response_relay(self, upstream):
        relay = Relay(upstream)
        server = self.cluster.enter_context(running(JsonServer(RelayHandler, relay)))
        return server.url, relay


class OrdinaryFixture(CoverCase):
    def runTest(self):
        job_id, draw = self.blue_card()
        status, card = http_json(self.workshop.url, "POST", "/seal", data={"job_id": job_id})
        self.assertEqual(200, status)
        self.assertEqual(PAPER, card["sheet_id"])
        self.assertEqual("sealed", card["status"])
        self.assertEqual([draw["receipt_id"]], [item["receipt_id"] for item in card["sources"]])
        self.restart_station()
        self.restart_workshop()
        self.assertEqual((200, card), http_json(self.workshop.url, "GET", "/read",
                                               query={"number": card["number"]}))
        print(json_text({"ordinary_card": card}))


def serve(port):
    with TemporaryDirectory(prefix="printshop-api-") as temp, ExitStack() as stack:
        root = Path(temp)
        key = secrets.token_bytes(32)
        station = stack.enter_context(running(serve_station(root / "station.sqlite", key)))
        workshop = stack.enter_context(serve_workshop(root / "workshop.sqlite", key, station.url, "", port))
        cutover = stack.enter_context(running(serve_cutover(root / "cutover.sqlite", key,
                                                            workshop.url, station.url)))
        workshop.app.cutover_url = cutover.url
        print(json_text({"workshop": workshop.url, "station": station.url, "cutover": cutover.url}), flush=True)
        run_server(workshop)


def main():
    parser = argparse.ArgumentParser(description="Printshop sample and local HTTP harness")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("smoke")
    api = commands.add_parser("serve")
    api.add_argument("--host", choices=["127.0.0.1"], required=True)
    api.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    if args.command == "serve":
        serve(args.port)
        return 0
    result = unittest.TextTestRunner(verbosity=2).run(OrdinaryFixture())
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
