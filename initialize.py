import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory

from cutover.requests import serve_cutover
from plotter.station import serve_station
from shop.http import serve_workshop
from workshop_core import json_text, request_json, running


SAMPLES = Path(__file__).with_name('samples.json')


def read_samples(path=SAMPLES):
    with path.open(encoding='utf-8') as source:
        return json.load(source)


def seed(workshop_url, path=SAMPLES):
    return request_json(workshop_url, 'POST', '/samples', data={'samples': read_samples(path)})


def freeze_sample(workshop_url, draft_key):
    proof = request_json(workshop_url, 'GET', '/proof', query={'draft_key': draft_key})
    return request_json(workshop_url, 'POST', '/freeze',
                        data={'draft_key': draft_key, 'version': proof['version']})


def draw_until_complete(workshop_url, station_url, job_id):
    while True:
        result = request_json(workshop_url, 'POST', '/next', data={'job_id': job_id})
        if result['status'] == 'complete':
            return
        if result['status'] != 'issued':
            raise RuntimeError(f'unexpected production state: {result}')
        request_json(station_url, 'POST', '/draw', data={'job_id': job_id, 'ticket': result['ticket']})


def demo():
    with TemporaryDirectory(prefix='printshop-demo-') as temp, ExitStack() as stack:
        root = Path(temp)
        key = secrets.token_bytes(32)
        station = stack.enter_context(running(serve_station(root / 'station.sqlite', key)))
        workshop = serve_workshop(root / 'workshop.sqlite', key, station.url, '')
        stack.callback(workshop.server_close)
        cutover = stack.enter_context(running(serve_cutover(root / 'cutover.sqlite', key,
                                                            workshop.url, station.url)))
        workshop.app.cutover_url = cutover.url
        stack.enter_context(running(workshop))

        print(json_text({'initialized': seed(workshop.url), 'reinitialized': seed(workshop.url)}))
        basic = freeze_sample(workshop.url, 'sample-basic')
        single = request_json(workshop.url, 'POST', '/open',
                              data={'revision_id': basic['revision_id'], 'sheet_id': 'demo-single'})
        draw_until_complete(workshop.url, station.url, single['job_id'])
        single_card = request_json(workshop.url, 'POST', '/seal', data={'job_id': single['job_id']})
        if [entry['color'] for entry in single_card['sources']] != ['蓝', '黄']:
            raise RuntimeError('single card differs from the two-layer sample')
        print(json_text({'single_card': single_card}))

        original = freeze_sample(workshop.url, 'sample-original')
        target = freeze_sample(workshop.url, 'sample-correction')
        old_id, new_id = original['revision_id'], target['revision_id']
        job = request_json(workshop.url, 'POST', '/open',
                           data={'revision_id': old_id, 'sheet_id': 'demo-change'})
        job_id = job['job_id']
        first = request_json(workshop.url, 'POST', '/next', data={'job_id': job_id})
        receipt = request_json(station.url, 'POST', '/draw', data={'job_id': job_id, 'ticket': first['ticket']})
        decision = request_json(cutover.url, 'POST', '/change',
                                data={'change_id': 'demo-correction', 'job_id': job_id, 'target_revision_id': new_id})
        if decision['status'] != 'accepted':
            raise RuntimeError(f'could not continue the sample card: {decision}')
        draw_until_complete(workshop.url, station.url, job_id)
        card = request_json(workshop.url, 'POST', '/seal', data={'job_id': job_id})
        archive = request_json(workshop.url, 'GET', '/read', query={'number': card['number']})
        surface = request_json(station.url, 'GET', '/view', query={'job_id': job_id})
        actual = [[mark['revision_id'], mark['position'], mark['color']] for mark in surface['marks']]
        downstream = [[source['revision_id'], source['position'], source['color']] for source in archive['sources']]
        expected = [[old_id, 0, '蓝'], [new_id, 0, '红'], [new_id, 2, '黄']]
        if actual != expected or downstream != expected or archive != card:
            raise RuntimeError('continued card has unexpected layers or sources')
        if archive['sources'][0]['receipt_id'] != receipt['receipt_id']:
            raise RuntimeError('continued card has an unexpected first receipt')
        print('POINTWISE_SCENARIO ' + json_text({
            'case_id': 'n6',
            'input': {'initial': original['steps'], 'target': target['steps'], 'first_draw': receipt},
            'expected': expected,
            'actual': actual,
            'downstream_expected': expected,
            'downstream_actual': downstream,
            'code_paths': ['cutover/handoff.py', 'plotter/station.py', 'shop/dispatch.py',
                           'delivery/handover.py', 'delivery/provenance.py'],
            'oracle': '按样例手数旧 e 蓝为原稿第 0 笔，目标第 1 笔 e 蓝已有，只余第 0 笔 f 红和第 2 笔 e 黄。',
        }))


def main():
    parser = argparse.ArgumentParser(description='工坊样例初始化和制卡演示')
    modes = parser.add_subparsers(dest='command', required=True)
    seed_parser = modes.add_parser('seed')
    seed_parser.add_argument('--workshop', required=True)
    modes.add_parser('demo')
    args = parser.parse_args()
    if args.command == 'seed':
        print(json_text(seed(args.workshop)))
    else:
        demo()


if __name__ == '__main__':
    main()
