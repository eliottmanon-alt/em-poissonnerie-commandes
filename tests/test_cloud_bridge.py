"""Confirmed orders survive restart and cloud delivery retries without duplicates."""
import io
import json
import logging
import os
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

import cloud_bridge
from storage import Store


class CloudBridgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {'EM_LOCAL_DB': self.tmp.name+'/orders.db',
            'EM_CLOUD_SYNC_URL': 'https://sync.example.invalid',
            'EM_CLOUD_SITE_TOKEN': 'fixture-token-'+'x'*64}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.store = Store()
        self.record = {'id': 'fixture-order', 'customer': {'email': ''},
                       'order': {'specialRequests': ['Demi-homard']}}
        self.log = logging.getLogger('cloud-test')

    def pending(self):
        with self.store.connect() as db:
            return self.store.run(db, 'SELECT state,attempt FROM em_cloud_events').fetchall()

    def test_confirmed_insert_is_durable_and_idempotent(self):
        self.store.insert(self.record, 'request-fixture', 'digest')
        self.store = Store()
        self.store.insert(dict(self.record, id='retry-id'), 'request-fixture', 'digest')
        with self.store.connect() as db:
            rows = self.store.run(db, 'SELECT payload FROM em_cloud_events').fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0][0])['order'], self.record)

    def test_failed_delivery_retries_then_stops_when_accepted(self):
        self.store.insert(self.record, 'request-fixture', 'digest')
        with patch('cloud_bridge.urllib.request.build_opener') as opener:
            opener.return_value.open.side_effect = urllib.error.URLError('offline')
            cloud_bridge.flush(self.store, self.log)
            self.assertEqual(self.pending(), [('pending', 1)])
            opener.return_value.open.side_effect = None
            opener.return_value.open.return_value.__enter__.side_effect = lambda: io.BytesIO(b'{"ok":true}')
            cloud_bridge.flush(self.store, self.log)
            self.assertEqual(self.pending(), [('accepted', 2)])
            req = opener.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url, 'https://sync.example.invalid/v1/site-orders')
            self.assertEqual(json.loads(req.data)['order'], self.record)
            cloud_bridge.flush(self.store, self.log)
            self.assertEqual(opener.return_value.open.call_count, 2)

    def test_invalid_origin_never_receives_credentials(self):
        for origin in ['http://sync.example.invalid', 'https://user:pass@sync.example.invalid',
                       'https://sync.example.invalid/path', 'https://sync.example.invalid?query=1']:
            with self.subTest(origin=origin), patch.dict(os.environ, {'EM_CLOUD_SYNC_URL': origin}), \
                    patch('cloud_bridge.urllib.request.build_opener') as opener:
                with self.assertRaises(ValueError):
                    cloud_bridge.flush(self.store, self.log)
                opener.assert_not_called()

    def test_database_driver_ready_before_background_transfer_starts(self):
        import importlib
        import sys
        def check_ready(*args):
            self.assertTrue(callable(sys.modules['psycopg'].connect))
        with patch('cloud_bridge.start', side_effect=check_ready) as start:
            import app
            importlib.reload(app)
            self.assertGreaterEqual(start.call_count, 1)
