"""Durable outbox from confirmed site orders to Cloudflare; no dependency on Windows."""
import hashlib,json,os,threading,time,urllib.request,urllib.error

def enqueue(store,db,record):
 # A stable event per order; subsequent cloud/mobile edits are never overwritten.
 event='site-'+hashlib.sha256(record['id'].encode()).hexdigest()
 store.run(db,'CREATE TABLE IF NOT EXISTS em_cloud_events (event TEXT PRIMARY KEY,payload TEXT NOT NULL,state TEXT NOT NULL,attempt INTEGER NOT NULL DEFAULT 0)')
 store.run(db,'INSERT INTO em_cloud_events(event,payload,state) VALUES (?,?,?) ON CONFLICT(event) DO NOTHING',(event,json.dumps({'event':event,'order':record},ensure_ascii=False),'pending'))

def flush(store,logger):
 url=os.environ.get('EM_CLOUD_SYNC_URL','').rstrip('/');token=os.environ.get('EM_CLOUD_SITE_TOKEN','')
 if not url or len(token)<32:return
 from urllib.parse import urlsplit
 u=urlsplit(url)
 if u.scheme!='https' or u.username or u.password or u.path or u.query or u.fragment or not u.hostname:raise ValueError('Invalid cloud origin')
 class NoRedirect(urllib.request.HTTPRedirectHandler):
  def redirect_request(self,*a,**k):return None
 with store.connect() as db:
  store.run(db,'CREATE TABLE IF NOT EXISTS em_cloud_events (event TEXT PRIMARY KEY,payload TEXT NOT NULL,state TEXT NOT NULL,attempt INTEGER NOT NULL DEFAULT 0)')
  rows=store.run(db,"SELECT event,payload FROM em_cloud_events WHERE state='pending' ORDER BY attempt,event LIMIT 10").fetchall()
 for event,payload in rows:
  state='pending'
  try:
   req=urllib.request.Request(url+'/v1/site-orders',data=payload.encode(),headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'},method='POST')
   with urllib.request.build_opener(NoRedirect()).open(req,timeout=12) as response:
    if json.load(response).get('ok'):state='accepted'
  except urllib.error.HTTPError as e:
   if e.code==409:state='conflict'
   logger.warning('Cloud order transfer awaiting retry (HTTP %s)',e.code)
  except Exception:logger.warning('Cloud order transfer awaiting retry')
  with store.connect() as db:store.run(db,'UPDATE em_cloud_events SET state=?,attempt=attempt+1 WHERE event=?',(state,event))

def start(store,logger):
 def loop():
  while True:
   try:flush(store,logger)
   except Exception:logger.warning('Cloud outbox temporarily unavailable')
   time.sleep(10)
 threading.Thread(target=loop,daemon=True,name='em-site-cloud').start()
