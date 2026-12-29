"""Integration with the real Flask checkout validation; no Stripe calls."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from unittest.mock import patch
import app
from storage import Store

class ClosureCheckoutTest(unittest.TestCase):
    def test_closure_prevents_payment_and_normal_order(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'DATABASE_URL':'','RENDER':'','EM_LOCAL_DB':tmp+'/test.sqlite3'}):
            store=Store()
            # Existing registered endpoints close over the original app.store.
            previous=app.store.__dict__.copy()
            app.store.__dict__.update(store.__dict__)
            try:
                client=app.app.test_client()
                day=datetime.now(ZoneInfo('Europe/Paris')).date()+timedelta(days=1)
                while day.weekday() not in (1,3,5): day+=timedelta(days=1)
                next_day=day+timedelta(days=1)
                while next_day.weekday() not in (1,3,5): next_day+=timedelta(days=1)
                order={'guests':1,'items':[{'name':next(iter(app.PRODUCTS)),'quantity':2}]}
                customer={'firstName':'Test','lastName':'Test','phone':'0600000000','email':'test@example.invalid','pickupDate':day.isoformat(),'pickupTime':'09:00'}
                payload={'order':order,'customer':customer}
                app.validate(payload)
                app.closures.update(app.store,0,[{'start':day.isoformat(),'end':day.isoformat(),'reason':'Test'}])
                with patch.object(app.payments,'enabled',return_value=False):
                    self.assertEqual(client.post('/api/orders',json=payload).json['error'],'pickup_closed')
                with patch.object(app.payments,'enabled',return_value=True), patch.object(app.payments,'settings',return_value=('','','test','https://example.invalid',True)),patch('payments.stripe.StripeClient') as stripe:
                    r=client.post('/api/payments/checkout',json=payload)
                    self.assertEqual(r.status_code,400)
                    self.assertEqual(r.json['error'],'pickup_closed')
                    stripe.assert_not_called()
                customer['pickupDate']=next_day.isoformat()
                app.validate(payload)
                self.assertEqual(app.store.orders(),[])
            finally:
                app.store.__dict__.clear();app.store.__dict__.update(previous)
if __name__=='__main__':unittest.main()
