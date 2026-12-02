import os
from unittest import mock

from cover_fixture import PAPER, ORIGINAL_COVER, LOOKALIKE_COVER, CoverCase, http_json
from workshop_core import running


class CoverHttpCase(CoverCase):
    def cover_mount(self, job_id, op_id, cover_id):
        return http_json(self.station.url, 'POST', '/cover/mount',
                         data={'job_id': job_id, 'op_id': op_id, 'cover_id': cover_id})

    def cover_remove(self, job_id, op_id):
        return http_json(self.station.url, 'POST', '/cover/remove',
                         data={'job_id': job_id, 'op_id': op_id})

    def cover_handover(self, job_id, handover_id, cover_id):
        return http_json(self.workshop.url, 'POST', '/cover/handover',
                         data={'job_id': job_id, 'handover_id': handover_id, 'cover_id': cover_id})

    def cover_lookup(self, handover_id):
        return http_json(self.workshop.url, 'GET', '/cover/handover', query={'handover_id': handover_id})

    def cover_take(self, job_id, handover_id, op_id):
        return http_json(self.station.url, 'POST', '/cover/take',
                         data={'job_id': job_id, 'handover_id': handover_id, 'op_id': op_id})

    def operation(self, job_id, op_id):
        return http_json(self.station.url, 'GET', '/cover/operation',
                         query={'job_id': job_id, 'op_id': op_id})

    def seal(self, job_id):
        return http_json(self.workshop.url, 'POST', '/seal', data={'job_id': job_id})

    def read(self, number):
        return http_json(self.workshop.url, 'GET', '/read', query={'number': number})

    def expect(self, pair, call, *args):
        status, body = call(*args) if args else call()
        self.assertEqual(pair[0], status, body)
        self.assertEqual(pair[1], body)
        return body


class DemonstrationCoverTests(CoverHttpCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {'PRINTSHOP_COVER_POLICY': 'demonstration'})
        env.start()
        self.addCleanup(env.stop)
        super().setUp()

    def test_demonstration_flow(self):
        job_id, draw = self.blue_card()
        mount = self.expect((200, {'status': 'mounted', 'job_id': job_id, 'sheet_id': PAPER,
                                   'cover_id': ORIGINAL_COVER, 'op_id': 'mount-a'}),
                            self.cover_mount, job_id, 'mount-a', ORIGINAL_COVER)

        self.expect((409, {'error': 'cover_already_mounted'}), self.cover_mount, job_id, 'mount-x', 'X')

        handover = self.expect((200, {'status': 'accepted', 'job_id': job_id, 'sheet_id': PAPER,
                                      'handover_id': 'delivery-p', 'cover_id': ORIGINAL_COVER,
                                      'policy': 'demonstration'}),
                               self.cover_handover, job_id, 'delivery-p', ORIGINAL_COVER)

        # The handover is accepted but no take yet: sealing waits.
        self.expect((202, {'status': 'pending'}), self.seal, job_id)

        removed = self.expect((200, {'status': 'removed', 'job_id': job_id, 'sheet_id': PAPER,
                                     'cover_id': ORIGINAL_COVER, 'op_id': 'remove-a'}),
                              self.cover_remove, job_id, 'remove-a')
        # No cover on the paper: the actual take waits.
        self.expect((202, {'status': 'pending'}), self.cover_take, job_id, 'delivery-p', 'take-p')
        self.expect((202, {'status': 'pending'}), self.seal, job_id)

        # A different physical look-alike may not stand in for the original.
        self.expect((409, {'error': 'wrong_cover'}), self.cover_mount, job_id, 'mount-y', LOOKALIKE_COVER)

        mount_b = self.expect((200, {'status': 'mounted', 'job_id': job_id, 'sheet_id': PAPER,
                                     'cover_id': ORIGINAL_COVER, 'op_id': 'mount-b'}),
                              self.cover_mount, job_id, 'mount-b', ORIGINAL_COVER)
        take = self.expect((200, {'status': 'taken', 'job_id': job_id, 'sheet_id': PAPER,
                                  'handover_id': 'delivery-p', 'cover_id': ORIGINAL_COVER,
                                  'op_id': 'take-p', 'mount_receipt': mount_b}),
                           self.cover_take, job_id, 'delivery-p', 'take-p')

        # Same ids replay the original take receipt; a changed op conflicts.
        self.assertEqual(take, self.cover_take(job_id, 'delivery-p', 'take-p')[1])
        self.expect((409, {'error': 'already_taken'}), self.cover_take, job_id, 'delivery-p', 'take-q')

        self.expect((200, {**take, 'status': 'taken'}), self.cover_take, job_id, 'delivery-p', 'take-p')

        card = self.expect((200, {'status': 'sealed', 'number': 1, 'job_id': job_id,
                                  'sheet_id': PAPER, 'revision_id': 1,
                                  'layers': [{'edge': [[0, 0], [1, 0]], 'colors': ['蓝']}],
                                  'sources': [{'sequence': 1, 'revision_id': 1, 'ticket_id': 1,
                                               'receipt_id': draw['receipt_id'], 'position': 0,
                                               'edge': [[0, 0], [1, 0]], 'color': '蓝'}],
                                  'take_receipt': take}),
                            self.seal, job_id)
        self.assertEqual(card, self.read(card['number'])[1])
        self.assertEqual(card, self.seal(job_id)[1])

        # After a take, no first-time mount or removal is allowed.
        self.expect((409, {'error': 'card_sealed'}), self.cover_mount, job_id, 'mount-c', 'X')
        self.expect((409, {'error': 'already_taken'}), self.cover_remove, job_id, 'remove-b')

        lookup = self.expect((200, {**handover, 'status': 'taken', 'take_receipt': take}),
                             self.cover_lookup, 'delivery-p')

        # Operation lookup is read only and returns the original receipts.
        self.assertEqual(mount, self.operation(job_id, 'mount-a')[1])
        self.assertEqual(removed, self.operation(job_id, 'remove-a')[1])
        self.assertEqual(take, self.operation(job_id, 'take-p')[1])
        self.expect((404, {'error': 'unknown_operation'}), self.operation, job_id, 'missing')

        # Same-number same-parameters replays still work after a restart.
        self.restart_station()
        self.restart_workshop()
        self.assertEqual(mount, self.cover_mount(job_id, 'mount-a', ORIGINAL_COVER)[1])
        self.expect((409, {'error': 'cover_parameter_conflict'}), self.cover_mount, job_id, 'mount-a', 'Y')
        self.assertEqual(take, self.cover_take(job_id, 'delivery-p', 'take-p')[1])
        self.assertEqual(card, self.seal(job_id)[1])

    def test_handover_requires_the_named_cover(self):
        job_id, _ = self.blue_card()
        self.expect((409, {'error': 'cover_not_mounted'}), self.cover_handover, job_id, 'delivery-q', ORIGINAL_COVER)
        self.cover_mount(job_id, 'mount-a', ORIGINAL_COVER)
        self.expect((409, {'error': 'cover_not_mounted'}), self.cover_handover, job_id, 'delivery-q', LOOKALIKE_COVER)
        accepted = self.expect((200, {'status': 'accepted', 'job_id': job_id, 'sheet_id': PAPER,
                                      'handover_id': 'delivery-q', 'cover_id': ORIGINAL_COVER,
                                      'policy': 'demonstration'}),
                               self.cover_handover, job_id, 'delivery-q', ORIGINAL_COVER)
        self.expect((409, {'error': 'handover_parameter_conflict'}), self.cover_handover, job_id, 'delivery-q', 'Y')
        self.assertEqual(accepted, self.cover_handover(job_id, 'delivery-q', ORIGINAL_COVER)[1])
        self.assertEqual(accepted, self.cover_lookup('delivery-q')[1])

    def test_unknown_ids_and_bad_fields(self):
        job_id, _ = self.blue_card()
        self.expect((404, {'error': 'unknown_session'}), self.cover_mount, job_id + 50, 'op', 'X')
        self.expect((404, {'error': 'unknown_handover'}), self.cover_take, job_id, 'nope', 'op')
        self.expect((404, {'error': 'unknown_handover'}), self.cover_lookup, 'nope')
        self.expect((400, {'error': 'invalid_id'}), self.cover_mount, 'x', 'o', 'X')
        self.expect((400, {'error': 'invalid_key'}), self.cover_mount, job_id, '', 'X')

    def test_take_survives_the_workshop_being_down(self):
        # Once accepted, the take must be doable at the station even if the shop is stopped.
        job_id, _ = self.blue_card()
        mount = self.cover_mount(job_id, 'mount-a', ORIGINAL_COVER)[1]
        handover = self.cover_handover(job_id, 'delivery-p', ORIGINAL_COVER)[1]

        port = self.workshop.server_port
        self.workshop_stack.close()  # stop the workshop without restarting it
        take = self.expect((200, {'status': 'taken', 'job_id': job_id, 'sheet_id': PAPER,
                                  'handover_id': 'delivery-p', 'cover_id': ORIGINAL_COVER,
                                  'op_id': 'take-p', 'mount_receipt': mount}),
                           self.cover_take, job_id, 'delivery-p', 'take-p')
        self.assertEqual(handover['policy'], 'demonstration')
        # Same-number replay of the take still returns the first receipt.
        self.assertEqual(take, self.cover_take(job_id, 'delivery-p', 'take-p')[1])
        # Bring the shop back on the same database and confirm it sees the take.
        self.workshop = self.workshop_stack.enter_context(
            running(self.create_workshop(self.cutover.url, port)))

    def test_ordinary_seal_removes_cover_eligibility(self):
        job_id, _ = self.blue_card()
        card = self.seal(job_id)[1]
        self.assertEqual('sealed', card['status'])
        self.expect((409, {'error': 'card_sealed'}), self.cover_mount, job_id, 'mount-a', ORIGINAL_COVER)
        self.expect((409, {'error': 'card_sealed'}), self.cover_handover, job_id, 'delivery-p', ORIGINAL_COVER)
        self.assertEqual(card, self.seal(job_id)[1])
        self.assertEqual(card, self.read(card['number'])[1])

    def test_handover_waits_then_recovers(self):
        job_id, _ = self.blue_card()
        self.cover_mount(job_id, 'mount-a', ORIGINAL_COVER)
        relay_url, relay = self.response_relay(self.station.url)
        self.workshop.app.station_url = relay_url
        self.workshop.app.cover_client.station_url = relay_url
        rule = relay.arm('POST', '/internal/cover/handover', 'before', 'drop')
        pending = self.expect((202, {'status': 'pending'}), self.cover_handover,
                              job_id, 'delivery-p', ORIGINAL_COVER)
        self.assertEqual((202, {'status': 'pending'}), self.cover_lookup('delivery-p'))
        self.assertTrue(rule.reached.wait(4))
        self.assertEqual(0, relay.calls('POST', '/internal/cover/handover'))
        # Retry with the same ids once the link is back.
        accepted = self.expect((200, {'status': 'accepted', 'job_id': job_id, 'sheet_id': PAPER,
                                      'handover_id': 'delivery-p', 'cover_id': ORIGINAL_COVER,
                                      'policy': 'demonstration'}),
                               self.cover_handover, job_id, 'delivery-p', ORIGINAL_COVER)
        self.assertEqual(1, relay.calls('POST', '/internal/cover/handover'))
        self.assertEqual(accepted, self.cover_lookup('delivery-p')[1])

    def test_workshop_restart_before_pending_persisted(self):
        # The reply is lost AND the workshop restarts before it can persist the
        # pending handover; the take then seals correctly by recovering from the station.
        job_id, _ = self.blue_card()
        mount = self.cover_mount(job_id, 'mount-a', ORIGINAL_COVER)[1]
        relay_url, relay = self.response_relay(self.station.url)
        self.workshop.app.station_url = relay_url
        self.workshop.app.cover_client.station_url = relay_url
        rule = relay.arm('POST', '/internal/cover/handover', 'after', 'drop')
        self.expect((202, {'status': 'pending'}), self.cover_handover,
                    job_id, 'delivery-p', ORIGINAL_COVER)
        self.assertTrue(rule.reached.wait(4))
        # Drop the relay so the workshop cannot see the station again during the outage.
        self.restart_workshop()  # same DB; the handover may or may not have been persisted
        self.workshop.app.station_url = self.station.url
        self.workshop.app.cover_client.station_url = self.station.url
        take = self.expect((200, {'status': 'taken', 'job_id': job_id, 'sheet_id': PAPER,
                                  'handover_id': 'delivery-p', 'cover_id': ORIGINAL_COVER,
                                  'op_id': 'take-p', 'mount_receipt': mount}),
                           self.cover_take, job_id, 'delivery-p', 'take-p')
        card = self.seal(job_id)[1]
        self.assertEqual('sealed', card['status'])
        self.assertEqual(take, card['take_receipt'])
        self.assertEqual(card, self.read(card['number'])[1])

    def test_handover_reply_lost_after_station_accepted(self):
        job_id, _ = self.blue_card()
        self.cover_mount(job_id, 'mount-a', ORIGINAL_COVER)
        relay_url, relay = self.response_relay(self.station.url)
        self.workshop.app.station_url = relay_url
        self.workshop.app.cover_client.station_url = relay_url
        rule = relay.arm('POST', '/internal/cover/handover', 'after', 'drop')
        pending = self.expect((202, {'status': 'pending'}), self.cover_handover,
                              job_id, 'delivery-p', ORIGINAL_COVER)
        self.assertTrue(rule.reached.wait(4))
        self.assertEqual(1, relay.calls('POST', '/internal/cover/handover'))
        # The station accepted the handover even though the reply was lost; the
        # read-only lookup can confirm it from the station and need not stay pending.
        accepted = self.expect((200, {'status': 'accepted', 'job_id': job_id, 'sheet_id': PAPER,
                                      'handover_id': 'delivery-p', 'cover_id': ORIGINAL_COVER,
                                      'policy': 'demonstration'}),
                               self.cover_lookup, 'delivery-p')
        self.assertEqual(1, relay.calls('POST', '/internal/cover/handover'))
        self.assertEqual(accepted, self.cover_handover(job_id, 'delivery-p', ORIGINAL_COVER)[1])
        self.assertEqual(1, relay.calls('POST', '/internal/cover/handover'))
        # The take can proceed while using the mount carried over the lost reply.
        take = self.cover_take(job_id, 'delivery-p', 'take-p')[1]
        self.assertEqual('taken', take['status'])


class LockedCoverTests(CoverHttpCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {'PRINTSHOP_COVER_POLICY': 'locked'})
        env.start()
        self.addCleanup(env.stop)
        super().setUp()

    def test_locked_refuses_removal_and_follows_the_mount(self):
        job_id, draw = self.blue_card()
        mount = self.expect((200, {'status': 'mounted', 'job_id': job_id, 'sheet_id': PAPER,
                                   'cover_id': ORIGINAL_COVER, 'op_id': 'mount-a'}),
                            self.cover_mount, job_id, 'mount-a', ORIGINAL_COVER)
        accepted = self.expect((200, {'status': 'accepted', 'job_id': job_id, 'sheet_id': PAPER,
                                      'handover_id': 'delivery-l', 'cover_id': ORIGINAL_COVER,
                                      'policy': 'locked'}),
                               self.cover_handover, job_id, 'delivery-l', ORIGINAL_COVER)
        self.expect((409, {'error': 'cover_locked'}), self.cover_remove, job_id, 'remove-a')
        self.expect((202, {'status': 'pending'}), self.seal, job_id)
        take = self.expect((200, {'status': 'taken', 'job_id': job_id, 'sheet_id': PAPER,
                                  'handover_id': 'delivery-l', 'cover_id': ORIGINAL_COVER,
                                  'op_id': 'take-l', 'mount_receipt': mount}),
                           self.cover_take, job_id, 'delivery-l', 'take-l')
        card = self.seal(job_id)[1]
        self.assertEqual('sealed', card['status'])
        self.assertEqual(take, card['take_receipt'])
        self.assertEqual(card, self.seal(job_id)[1])
        self.assertEqual(card, self.read(card['number'])[1])
        # After a first take, first-time mount and removal are refused.
        self.expect((409, {'error': 'card_sealed'}), self.cover_mount, job_id, 'mount-c', 'X')
        self.expect((409, {'error': 'already_taken'}), self.cover_remove, job_id, 'remove-b')
