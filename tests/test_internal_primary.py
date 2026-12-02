"""Story regression: public primary + verified internal corroborating copy.

Covers the task brief's invariants:

* unauthorized requests never see internal slots or their copies, and their
  scores / gap spreads / filter counts stay identical to a public-only catalog;
* an authorized battery request whose public primary lacks the connector keeps
  the PUBLIC key as the rendered primary while a *verified* internal port
  supplies the berth witness;
* an unverified internal port cannot adjudicate the primary replacement;
* retiring the internal copy in a new generation makes the next review change
  verdict while the public primary remains active and support follows evidence.
"""

import json
import tempfile
from pathlib import Path

from cargowatt.dock_choice.corroboration import verify_port
from tests.fixture import Base, QUERY


AT = 12000
CONNECTOR = 'dock-c'

POLICY = {
    'aliases': {'换电快充': '货运快充'},
    'selection': {},
    'guard': {'duration': 300, 'required_facets': ['class']},
    'signal': {},
    'operation': {},
}

BATTERY_FACETS = {'class': '补能', 'connector': CONNECTOR,
                  'watt_hours': '880', 'pack_size': '1500', 'current_wh': '500'}


def public_main(**overrides):
    row = {
        'key': 'station-main', 'revision': 1,
        'title': '货运快充公开主泊位', 'body': '公开主位，自身缺 dock-c 兼容口参数。',
        'region': 'central', 'group': 'garage', 'roles': [],
        'tags': ['货运快充', '补能'],
        'facets': {'route': 'board/near', 'class': '补能'},
        'starts': 11000, 'ends': 16000,
        'attributes': {
            'capacity': 2, 'entity': 'counter-1',
            'busy': [[11000, 11700]],
            'electrical': [{'modes': ['dock-a'], 'watts': 3200, 'marshal_wait': 4}],
        },
    }
    row.update(overrides)
    return row


def internal_copy(verified_marker=True, **overrides):
    outlet = {'modes': [CONNECTOR], 'watts': 4800, 'marshal_wait': 2}
    if verified_marker is True:
        outlet['verified_at'] = 11900
    elif isinstance(verified_marker, dict):
        outlet.update(verified_marker)
    elif verified_marker is False:
        outlet['verified'] = False
    row = {
        'key': 'station-inner', 'revision': 1,
        'title': '货运快充内部兼容电柜',
        'body': '内部副本，携带已证实的 dock-c 兼容口，内部调度佐证用。',
        'region': 'central', 'group': 'garage', 'roles': ['internal'],
        'tags': ['货运快充', '补能'],
        'facets': {'route': 'board/near', 'class': '补能'},
        'starts': 11060, 'ends': 16200,
        'attributes': {
            'capacity': 3, 'entity': 'counter-1',
            'busy': [[11000, 11700]],
            'electrical': [outlet],
        },
    }
    row.update(overrides)
    return row


def release(records, expected_epoch=0, remove=None):
    payload = {'expected_epoch': expected_epoch, 'operator': 'duty-desk',
               'records': records, 'policy': POLICY}
    if remove:
        payload['remove'] = remove
    return payload


def battery_request(roles=(), request_id='review'):
    return {'query': '换电快充', 'actor': 'desk', 'at': AT, 'limit': 4,
            'request_id': request_id, 'roles': list(roles), 'facets': dict(BATTERY_FACETS)}


class InternalPrimaryStory(Base):
    def publish_story(self, desk=None, records=None, expected_epoch=0, remove=None):
        desk = desk or self.desk
        records = [public_main(), internal_copy()] if records is None else records
        return desk.catalog.promote(release(records, expected_epoch, remove))

    def desk_with(self, records):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        from cargowatt.flow import Desk
        desk = Desk(Path(scratch.name))
        desk.catalog.promote(release(records))
        return desk

    def test_unauthorized_response_has_no_internal_copy_and_keeps_metrics(self):
        self.publish_story()
        full = self.desk.find(battery_request(roles=(), request_id='no-role-full'))
        blob = json.dumps(full, ensure_ascii=False)

        # No internal copy may leak through any field of the public response.
        self.assertNotIn('station-inner', blob)
        self.assertNotIn('内部兼容电柜', blob)
        self.assertNotIn('verified_at', blob)
        self.assertNotIn('4800', blob)
        self.assertEqual(full['primary_adjudication'], [])
        self.assertEqual([item['key'] for item in full['items']], [])
        self.assertEqual(full['filtered'], {'CONNECTOR_NOT_AVAILABLE': 1})

        # The same unauthorized request against a catalog without the internal
        # copy must produce identical scores / gap / filter counts.
        public_only = self.desk_with([public_main()])
        baseline = public_only.find(battery_request(roles=(), request_id='no-role-public'))
        compared = ('items', 'decision', 'margin', 'verification', 'filtered',
                    'selection_metrics', 'signals', 'recalled', 'search',
                    'status', 'below_floor')
        for field in compared:
            self.assertEqual(full.get(field), baseline.get(field), field)

    def test_curated_public_sample_keeps_golden_scores_gap_and_filters(self):
        self.publish()  # shipped register.json + request.json (no roles)
        answer = self.desk.find(QUERY)
        self.assertEqual([item['key'] for item in answer['items']], ['backup', 'first'])
        self.assertEqual([item['score'] for item in answer['items']], [0.93015, 0.79965])
        self.assertEqual(answer['margin'], 0.1305)
        self.assertEqual(answer['filtered'], {})
        self.assertEqual(answer['selection_metrics'],
                         {'shown': 2, 'eligible': 2, 'groups_shown': 2,
                          'groups_eligible': 2, 'mean_score': 0.8649})
        self.assertEqual(answer['signals']['origins'], {'FEATURE_V2': 2})
        self.assertEqual(answer['recalled'], 2)
        self.assertEqual(answer['primary_adjudication'], [])

    def test_verified_internal_port_keeps_public_primary_and_gives_berth(self):
        self.publish_story()
        answer = self.desk.find(battery_request(roles=['internal'], request_id='internal-ok'))

        self.assertEqual(answer['status'], 'ready')
        self.assertEqual(answer['decision'], 'SUGGESTED')
        # The rendered primary is the stable PUBLIC key, never the internal copy.
        self.assertEqual([item['key'] for item in answer['items']], ['station-main'])
        primary = answer['items'][0]
        self.assertEqual(primary['supporting_entries'], 2)
        self.assertEqual(primary['position'], 1)

        witness = [e for e in primary['evidence'] if e['type'] == 'operator_check']
        self.assertEqual(len(witness), 1)
        self.assertEqual({k: witness[0][k] for k in ('dwell_minutes', 'point_watts')},
                         {'dwell_minutes': 19, 'point_watts': 4800})
        corrob = [e for e in primary['evidence'] if e['type'] == 'primary_corroboration']
        self.assertEqual(len(corrob), 1)
        self.assertEqual(corrob[0]['source'], 'station-inner')
        self.assertTrue(corrob[0]['verified'])
        self.assertEqual(corrob[0]['connector'], CONNECTOR)

        adj = answer['primary_adjudication']
        self.assertEqual(len(adj), 1)
        self.assertEqual(adj[0]['primary'], 'station-main')
        self.assertEqual(adj[0]['corroborated_by'], ['station-inner'])
        self.assertTrue(adj[0]['verified'])
        self.assertEqual(adj[0]['witness']['point_watts'], 4800)
        self.assertEqual(answer['verification']['observed_confirmations'], 1)
        self.assertEqual(answer['selection_metrics']['shown'], 1)
        self.assertEqual(answer['selection_metrics']['eligible'], 2)

        # The internal source is named only in the authorized provenance; the
        # response still never renders the internal row's title/body/attributes.
        blob = json.dumps(answer, ensure_ascii=False)
        self.assertIn('station-inner', blob)
        self.assertNotIn('内部兼容电柜', blob)
        self.assertNotIn('attributes', primary)

    def test_primary_key_does_not_shift_with_roles_for_authorized_review(self):
        self.publish_story()
        # Same body shape, distinct id per role namespace; role set is the only
        # difference that changes visibility.
        unauth = self.desk.find(battery_request(roles=(), request_id='role-check-public'))
        auth = self.desk.find(battery_request(roles=['internal'], request_id='role-check-internal'))
        self.assertEqual([i['key'] for i in unauth['items']], [])
        self.assertEqual([i['key'] for i in auth['items']], ['station-main'])
        # Repeating the identical authorized request inside the epoch replays.
        self.assertEqual(self.desk.find(battery_request(roles=['internal'],
                                                         request_id='role-check-internal')), auth)

    def test_unverified_port_cannot_adjudicate_primary_replacement(self):
        self.publish_story(records=[public_main(), internal_copy(verified_marker=False)])
        answer = self.desk.find(battery_request(roles=['internal'], request_id='internal-unverified'))
        self.assertEqual(answer['primary_adjudication'], [])
        self.assertFalse(any(e['type'] == 'primary_corroboration'
                             for item in answer['items'] for e in item['evidence']))

        row = internal_copy(verified_marker=False)
        witness = {'type': 'operator_check', 'dwell_minutes': 19, 'point_watts': 4800}
        self.assertIsNone(verify_port(row, CONNECTOR, AT, witness))
        verified_row = internal_copy(verified_marker={'verified': True})
        self.assertEqual(verify_port(verified_row, CONNECTOR, AT, witness)['basis'],
                         'VERIFIED_PORT_MARK')
        plain_row = internal_copy(verified_marker=None)
        # A computed witness from a certified outlet is itself the proof basis.
        self.assertEqual(verify_port(plain_row, CONNECTOR, AT, witness)['basis'],
                         'OPERATOR_WITNESS')

    def test_retiring_internal_copy_forces_re_review_while_public_remains(self):
        self.publish_story()
        review = battery_request(roles=['internal'], request_id='re-review')
        before = self.desk.find(review)
        self.assertEqual(before['status'], 'ready')
        self.assertEqual(before['items'][0]['key'], 'station-main')
        self.assertEqual(len(before['primary_adjudication']), 1)

        # Discontinue the internal copy in a new activation generation.
        self.desk.catalog.promote(release([], expected_epoch=1,
                                          remove=[{'key': 'station-inner', 'revision': 2}]))
        self.assertEqual(self.desk.catalog.read().version, 2)

        after = self.desk.find(dict(review))
        self.assertEqual(after['epoch'], 2)
        self.assertNotEqual(after['status'], before['status'])
        self.assertEqual(after['status'], 'no_match')
        self.assertEqual(after['decision'], 'EMPTY_CANDIDATES')
        self.assertEqual(after['items'], [])
        self.assertEqual(after['primary_adjudication'], [])
        self.assertEqual(after['filtered'], {'CONNECTOR_NOT_AVAILABLE': 1})
        self.assertNotIn('station-inner', json.dumps(after, ensure_ascii=False))

        # The public primary is still an active catalog entry.
        self.assertIn('station-main', self.desk.catalog.read().rows)

        # The old generation's decision is retained; the new one was re-evaluated.
        old_receipt = self.desk.receipts.recall_decision(1, 're-review')['response']
        new_receipt = self.desk.receipts.recall_decision(2, 're-review')['response']
        self.assertEqual(old_receipt['status'], 'ready')
        self.assertEqual(new_receipt['status'], 'no_match')

        # Unauthorized callers in the new generation stay leak-free and stable.
        public_after = self.desk.find(battery_request(roles=(), request_id='after-removal-public'))
        self.assertEqual(public_after['filtered'], {'CONNECTOR_NOT_AVAILABLE': 1})
        self.assertNotIn('station-inner', json.dumps(public_after, ensure_ascii=False))

    def test_battery_facets_absent_means_no_cross_copy_adjudication(self):
        self.publish_story()
        plain = {'query': '换电快充', 'at': AT, 'limit': 4, 'request_id': 'no-energy',
                 'roles': ['internal'], 'facets': {'class': '补能'}}
        answer = self.desk.find(plain)
        self.assertEqual(answer['primary_adjudication'], [])
        # The entity group still renders the stable public face by role class.
        self.assertEqual(answer['items'][0]['key'], 'station-main')
        self.assertEqual(answer['items'][0]['supporting_entries'], 2)
