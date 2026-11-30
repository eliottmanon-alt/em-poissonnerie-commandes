import ast,hashlib,importlib,json,os,tempfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo
import pytest
from flask import Flask
import cloud_connector,cloud_bridge
from storage import Store

@pytest.fixture
def app():
 app=Flask(__name__);app.register_blueprint(cloud_connector.bp);return app

def test_supplier_requires_auth_and_configuration(app):
 with patch.dict(os.environ,{'EM_CONNECTOR_TOKEN':'x'*64},clear=True):
  assert app.test_client().post('/internal/criee/purchases',json={}).status_code==401
  r=app.test_client().post('/internal/criee/purchases',headers={'Authorization':'Bearer '+'x'*64},json={'day':datetime.now(ZoneInfo('Europe/Paris')).strftime('%Y-%m-%d')})
  assert r.status_code==503 and r.json=={'error':'configuration_required'}

def test_real_tariff_engine_and_supplier_dedup(app):
 from module_criee_rochelle import SyncResult
 today=datetime.now(ZoneInfo('Europe/Paris'));date=today.strftime('%d/%m/%Y');rules=json.loads((Path(__file__).resolve().parents[2]/'PC/regles.json').read_text());raw={'source':'CRIÉE LA ROCHELLE','espece':'BAR','taille':'','prix_achat':8.5,'quantite':2,'achat_id':'LR|fixture|1','date_achat':date,'valeur_achat':17}
 key=cloud_connector.override_key('CRIÉE LA ROCHELLE','BAR','')
 ctx={'tariff':{'name':'Essai','raw_rows':[],'sale_overrides':{key:{'prix1':29.9}},'purchase_overrides':{key:9.5}},'rules':rules}
 env={'EM_CONNECTOR_TOKEN':'x'*64,'EM_CRIEE_USERNAME':'fixture','EM_CRIEE_PASSWORD':'fixture'}
 with patch.dict(os.environ,env),patch('module_criee_rochelle.CrieeLaRochelleClient') as client:
  client.return_value.fetch_purchases.return_value=SyncResult(rows=[raw])
  c=app.test_client();payload={'day':today.strftime('%Y-%m-%d'),'context':ctx}
  r=c.post('/internal/criee/purchases',headers={'Authorization':'Bearer '+'x'*64},json=payload);assert r.status_code==200
  assert r.json['products'][0]['purchase_price']==9.5
  assert r.json['products'][0]['selected_price_display']=='29,90 €'
  assert r.json['purchase_added']==1 and len(r.json['context']['tariff']['raw_rows'])==1
  payload['context']=r.json['context'];r=c.post('/internal/criee/purchases',headers={'Authorization':'Bearer '+'x'*64},json=payload)
  assert r.json['purchase_added']==0 and len(r.json['context']['tariff']['raw_rows'])==1
  client.return_value.fetch_purchases.return_value=SyncResult(rows=[dict(raw,date_achat='2000-01-01')]);r=c.post('/internal/criee/purchases',headers={'Authorization':'Bearer '+'x'*64},json=payload)
  assert r.status_code==502 and r.json=={'error':'supplier_unavailable'}

def test_calculation_functions_identical_to_pc():
 source=(Path(__file__).resolve().parents[2]/'PC/module_tarifs.pyw').read_text();cloud=(Path(__file__).resolve().parents[1]/'tariff_core.py').read_text()
 pc={n.name:ast.dump(n) for n in ast.parse(source).body if isinstance(n,ast.FunctionDef)}
 for n in ast.parse(cloud).body:
  if isinstance(n,ast.FunctionDef):assert ast.dump(n)==pc[n.name]

def test_site_outbox_persists_and_deduplicates(tmp_path):
 with patch.dict(os.environ,{'EM_LOCAL_DB':str(tmp_path/'orders.db'),'DATABASE_URL':''},clear=True):
  store=Store();order={'id':'WEB-fixture','customer':{},'order':{}}
  with store.connect() as db:cloud_bridge.enqueue(store,db,order);cloud_bridge.enqueue(store,db,order)
  restarted=Store()
  with restarted.connect() as db:assert restarted.run(db,'SELECT count(*) FROM em_cloud_events').fetchone()[0]==1
