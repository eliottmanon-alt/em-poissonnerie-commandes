"""Tests for persisted pickup closure periods and stale revisions."""
import os
import tempfile
import unittest
from unittest.mock import patch
from flask import Flask, jsonify, request
from storage import Store
import closures

class ClosureTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ, {'DATABASE_URL':'','RENDER':'','EM_LOCAL_DB':self.temp.name+'/test.sqlite3'})
        self.env.start()
        self.store=Store()
        self.app=Flask(__name__)
        def denied():
            if request.headers.get('X-EM-API-Key')!='test':
                return jsonify(ok=False),401
        closures.register(self.app,self.store,denied)
        self.client=self.app.test_client()
        self.auth={'X-EM-API-Key':'test'}
        self.rows=[{'start':'2027-01-11','end':'2027-01-24','reason':'Congés'}]
    def tearDown(self):
        self.env.stop();self.temp.cleanup()
    def test_public_and_private(self):
        self.assertEqual(self.client.get('/api/closures').json['periods'],[])
        self.assertEqual(self.client.get('/api/sync/closures').status_code,401)
        self.assertEqual(self.client.put('/api/sync/closures',json={'revision':0,'periods':self.rows}).status_code,401)
    def test_publish_bounds_and_reopen(self):
        r=self.client.put('/api/sync/closures',headers=self.auth,json={'revision':0,'periods':self.rows})
        self.assertEqual(r.status_code,200)
        doc=self.client.get('/api/closures').json
        for day in ('2027-01-11','2027-01-12','2027-01-24'):
            self.assertTrue(closures.is_closed(doc,day))
        for day in ('2027-01-10','2027-01-25'):
            self.assertFalse(closures.is_closed(doc,day))
        self.assertEqual(self.client.put('/api/sync/closures',headers=self.auth,json={'revision':0,'periods':[]}).status_code,409)
        self.assertEqual(self.client.get('/api/closures').json,doc)
        self.assertEqual(self.client.put('/api/sync/closures',headers=self.auth,json={'revision':1,'periods':[]}).status_code,200)
        self.assertEqual(self.client.get('/api/closures').json['periods'],[])
    def test_bad_dates(self):
        for start,end in [('2027-02-30','2027-03-01'),('2027-01-26','2027-01-25'),('20270111','2027-01-24')]:
            r=self.client.put('/api/sync/closures',headers=self.auth,json={'revision':0,'periods':[{'start':start,'end':end}]})
            self.assertEqual(r.status_code,400)
        self.assertEqual(self.client.get('/api/closures').json['revision'],0)
if __name__=='__main__':unittest.main()
