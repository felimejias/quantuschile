import importlib.util, json, pathlib, sqlite3, sys, tempfile, unittest
from unittest.mock import patch
from datetime import datetime
ROOT=pathlib.Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'candidate'))
import do_publication_calendar as cal

def module(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
watch=module('watch',ROOT/'candidate/scripts/do_health_watchdog.py')
download=module('download',ROOT/'candidate/do_ediciones.py')
physical=module('cross',ROOT/'candidate/scripts/do_tier3_cross_watchdog.py')

def page(day='08',month='Diciembre',year='2026',extra=''):
 return f'<strong>Martes {day} de {month} de {year}</strong>'+extra
ABSENT=page(extra='<a href="/publicaciones/2026/12/08/sumarios/.pdf"></a><p>No existen publicaciones en esta edición en la fecha seleccionada</p>')
MULTI=page('07',extra='<a href="index.php?date=07-12-2026&amp;edition=44618&v=1">uno</a><a href="index.php?date=07-12-2026&amp;edition=44618-B&v=2">dos</a>')

class CalendarTests(unittest.TestCase):
 def test_absent_verified(self):self.assertEqual(cal.parse_catalog(ABSENT,'2026-12-08')['status'],'no_publication')
 def test_multi_edition_suffix(self):self.assertEqual(cal.parse_catalog(MULTI,'2026-12-07')['editions'],['44618','44618-B'])
 def test_wrong_day_rejected(self):
  with self.assertRaises(cal.SourceUnavailable):cal.parse_catalog(ABSENT,'2026-12-07')
 def test_unknown_html_not_absence(self):
  with self.assertRaises(cal.SourceUnavailable):cal.parse_catalog(page(extra='Blocked'),'2026-12-08')
 def test_network_failure_not_absence(self):
  with tempfile.TemporaryDirectory() as d:
   result=cal.publication_evidence('2026-12-08',d,fetch=lambda u:(_ for _ in ()).throw(TimeoutError()))
   self.assertEqual(result['status'],'source_error')
 def test_cached_absence_expires_late_publication(self):
  with tempfile.TemporaryDirectory() as d:
   cal.publication_evidence('2026-12-08',d,now=1000,fetch=lambda u:ABSENT)
   published=page(extra='<a href="/publicaciones/2026/12/08/sumarios/44619-B.pdf">sumario</a>')
   self.assertEqual(cal.publication_evidence('2026-12-08',d,now=1601,fetch=lambda u:published)['status'],'published')
 def test_unavailable_prior_day_not_skipped(self):
  e=cal.latest_publication('2026-12-08',lookup=lambda d:{'status':'source_error','date':str(d)})
  self.assertEqual(e['status'],'source_error')
 def test_utc_midnight_regression(self):
  class Clock(datetime):
   @classmethod
   def now(cls,tz=None):return datetime(2026,12,8,21,4,tzinfo=cal.ZONE)
  old=module('old_watch',ROOT/'before/oracle/opt/quantus/portal/scripts/do_health_watchdog.py')
  with tempfile.TemporaryDirectory() as d:
   issues=[]
   with patch.object(old,'datetime',Clock),patch.object(old,'run_cmd',return_value=(0,'')):
    self.assertEqual(old.check_daily_ingestion(issues,pathlib.Path(d)),'FALLA_DE_ANALISIS')
   self.assertTrue(issues)
   issues=[]
   with patch.object(watch,'datetime',Clock),patch.object(watch,'publication_evidence',return_value={'status':'no_publication','editions':[]}):
    self.assertEqual(watch.check_daily_ingestion(issues,pathlib.Path(d)),'SIN_PUBLICACION_CONFIRMADA')
   self.assertEqual(issues,[])
 def test_sunday_extra_not_skipped(self):
  class Clock(datetime):
   @classmethod
   def now(cls,tz=None):return datetime(2026,12,6,18,tzinfo=cal.ZONE)
  with tempfile.TemporaryDirectory() as d,patch.object(watch,'datetime',Clock),patch.object(watch,'publication_evidence',return_value={'status':'published','editions':['44617-B']}):
   issues=[];watch.check_daily_ingestion(issues,pathlib.Path(d));self.assertTrue(issues)
 def test_incomplete_multiple_editions(self):
  with tempfile.TemporaryDirectory() as d:
   p=pathlib.Path(d)/'2026-12-07';p.mkdir();(p/'articulos.json').write_text(json.dumps({'articulos':[{'edicion':'44618'}]}))
   with patch.object(watch,'publication_evidence',return_value={'status':'published','editions':['44618','44618-B']}):
    issues=[];watch.check_daily_ingestion(issues,pathlib.Path(d),'2026-12-07');self.assertEqual(issues[0]['code'],'ingestion_editions:2026-12-07')
 def test_invalid_json_detected(self):
  with tempfile.TemporaryDirectory() as d:
   p=pathlib.Path(d)/'2026-12-07';p.mkdir();(p/'articulos.json').write_text('{')
   with patch.object(watch,'publication_evidence',return_value={'status':'published','editions':['44618']}):
    issues=[];watch.check_daily_ingestion(issues,pathlib.Path(d),'2026-12-07');self.assertTrue(issues[0]['code'].startswith('ingestion_corrupt'))
 def test_download_all_editions(self):
  evidence={'status':'published','editions':['44618','44618-B']}
  def parse(text,day,edition):return [{'fecha':day,'edicion':edition,'carpeta':'01','cve':100001 if edition=='44618' else 100002,'seccion':'Normas Generales','titulo':'Verified'}]
  def article(meta,destino=None):
   meta.update(texto='Test publication',url=download._url_articulo(meta['fecha'],meta['edicion'],meta['carpeta'],meta['cve']));return meta
  with tempfile.TemporaryDirectory() as d,patch.object(download,'EDICIONES_DIR',d),patch.object(download,'publication_evidence',return_value=evidence),patch.object(download,'descargar_pdf',return_value=b'%PDF'),patch.object(download,'_leer_texto_pdf_rapido',return_value='sumario'),patch.object(download,'_parsear_sumario',side_effect=parse),patch.object(download,'_descargar_articulo',side_effect=article):
   result=download.descargar_edicion('2026-12-07');self.assertEqual(len(result['articulos']),2);self.assertTrue(result['coverage_complete'])
   self.assertEqual(cal.edition_coverage(result),set(evidence['editions']))
 def test_download_error_preserves_previous_index(self):
  with tempfile.TemporaryDirectory() as d,patch.object(download,'EDICIONES_DIR',d),patch.object(download,'publication_evidence',return_value={'status':'source_error','error':'timeout'}):
   p=pathlib.Path(d)/'2026-12-07';p.mkdir();(p/'articulos.json').write_text('original')
   with self.assertRaises(cal.SourceUnavailable):download.descargar_edicion('2026-12-07')
   self.assertEqual((p/'articulos.json').read_text(),'original')
 def test_snapshot_observations_bound_and_private(self):
  with tempfile.TemporaryDirectory() as d:
   cal.record_observation(d,'oracle',{'ok':False,'issues':[{'code':'source_error'}]})
   cal.record_observation(d,'oracle',{'ok':True,'issues':[]})
   value=json.loads((pathlib.Path(d)/'data/do_resilience/oracle.json').read_text());self.assertEqual(len(value['history']),2)

class RecoveryTests(unittest.TestCase):
 def test_no_green_dashboard_without_evidence(self):
  import do_resilience_health as h
  with tempfile.TemporaryDirectory() as d:
   result=h.get_snapshot(d,now=2000)
   self.assertTrue(all(not n['fresh'] and not n['disk'] for n in result['nodes']))
 def test_stale_and_future_telemetry(self):
  import do_resilience_health as h
  for observed in [1000,3000]:
   with tempfile.TemporaryDirectory() as d:
    cal.atomic_json(pathlib.Path(d)/'data/do_resilience/node.json',{'node':'oracle','observed_at':observed,'disk':{'used_pct':12}})
    result=h.get_snapshot(d,now=2000);self.assertFalse(result['oracle']['fresh']);self.assertEqual(result['oracle']['disk'],{})
 def test_stale_watchdog_is_not_healthy(self):
  import do_resilience_health as h
  with tempfile.TemporaryDirectory() as d:
   cal.atomic_json(pathlib.Path(d)/'data/do_resilience/node.json',{'node':'oracle','observed_at':2000,'disk':{'used_pct':12},'watchdog':{'last_run_ts':1,'last_ok':True}})
   self.assertFalse(h.get_snapshot(d,now=2000)['oracle']['watchdog_fresh'])
 def test_restore_snapshot_and_corrupt_transfer(self):
  import do_standby_snapshot as backup
  with tempfile.TemporaryDirectory() as d:
   base=pathlib.Path(d)/'source';(base/'data').mkdir(parents=True)
   with sqlite3.connect(base/'data/quantus_ecosystem.db') as conn:
    conn.executescript('CREATE TABLE clientes(rut TEXT);CREATE TABLE do_billing_orders(id TEXT);CREATE TABLE do_billing_payments(id TEXT);CREATE TABLE do_billing_periods(id TEXT);CREATE TABLE do_billing_outbox(id TEXT);')
    conn.execute("INSERT INTO clientes VALUES ('TEST')")
   with sqlite3.connect(base/'data/do_intelligence.sqlite3') as conn:conn.execute('CREATE TABLE samples(id INTEGER)')
   (base/'do_people.json').write_text('[]')
   dest=pathlib.Path(d)/'backup';m=backup.export(dest,base)
   self.assertTrue(backup.validate(dest/'current',m))
   with sqlite3.connect((dest/'current/quantus_ecosystem.db').resolve().as_uri()+'?mode=ro',uri=True) as conn:self.assertEqual(conn.execute('SELECT count(*) FROM clientes').fetchone()[0],1)
   (dest/'current/do_people.json').write_text('truncated')
   with self.assertRaisesRegex(ValueError,'snapshot_hash_mismatch'):backup.validate(dest/'current',m)
 def test_snapshot_promotion_only_after_validation(self):
  import do_standby_snapshot as backup
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d);(root/'old').mkdir();backup.publish_link(root,'old')
   with self.assertRaises(Exception):backup.validate(root,{'files':{}})
   self.assertEqual((root/'current').resolve(),(root/'old').resolve())
 def test_two_independent_app_routes_preserve_auth(self):
  import ast
  for node in ['oracle','azure']:
   tree=ast.parse((ROOT/'candidate'/node/'app.py').read_text())
   for name in ['maestro_servidores','api_infraestructura_salud']:
    functions=[f for f in tree.body if isinstance(f,ast.FunctionDef) and (f.name==name or (name=='api_infraestructura_salud' and any('/api/infraestructura/salud' in ast.unparse(d) for d in f.decorator_list)))]
    self.assertTrue(functions)
    self.assertIn('require_master_login()',ast.unparse(functions[0]))
 def test_rejected_legacy_delivery_not_recorded_as_sent(self):
  import ast,types
  code=(ROOT/'candidate/do_personas_monitor.py').read_text();tree=ast.parse(code)
  f=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='procesar_publicacion')
  calls=[]
  env={'registry_context_block':lambda *a:('',[]),'infer_match_type':lambda *a:'rut','premium_analysis_for_alert':lambda *a,**k:None,'dispatch':lambda *a,**k:{'channels':{'email':{'status':'failed'}}},'marcar_notificado':lambda *a,**k:calls.append(k)}
  app=types.ModuleType('app');app.client_key_for=lambda *a:'test'
  link=types.ModuleType('communications.linkedin');link.linkedin_configured=lambda:False
  with patch.dict(sys.modules,{'app':app,'communications.linkedin':link}):
   exec(compile(ast.Module(body=[f],type_ignores=[]),'isolated','exec'),env)
   with self.assertRaisesRegex(RuntimeError,'delivery_not_accepted'):env['procesar_publicacion']({'nombre_completo':'TEST'},'snippet','https://example.invalid',[])
  self.assertEqual(calls,[])
 def test_http_errors_and_tls_are_not_absence(self):
  import ssl,urllib.error
  for error in [ssl.SSLError('failed'),urllib.error.HTTPError('https://example.invalid',429,'limited',{},None),urllib.error.HTTPError('https://example.invalid',503,'down',{},None)]:
   with tempfile.TemporaryDirectory() as d:
    result=cal.publication_evidence('2026-12-08',d,fetch=lambda _,e=error:(_ for _ in ()).throw(e));self.assertEqual(result['status'],'source_error')

class BillingSafetyTests(unittest.TestCase):
 def setUp(self):
  sys.path.insert(0,str(ROOT/'support'))
  from do_billing.core import BillingStore
  self.temp=tempfile.TemporaryDirectory();self.store=BillingStore(pathlib.Path(self.temp.name)/'test.db',writer_role='writer');self.store.migrate()
  self.args=('11.111.111-1','Persona Prueba Aislada','test@example.invalid')
  self.order=self.store.create_order(*self.args,consent={'privacy':True},payment_mode='one_time')
 def tearDown(self):self.temp.cleanup()
 def enqueue(self):
  with self.store.transaction() as db:
   db.execute("INSERT INTO do_billing_outbox(outbox_id,logical_key,order_id,kind,recipient,payload_json,status,next_attempt_at) VALUES ('test','one-event',?,'legal_alert','test@example.invalid','{}','pending',0)",(self.order['order_id'],))
 def test_repeated_order_not_duplicated(self):
  second=self.store.create_order(*self.args,consent={'privacy':True},payment_mode='one_time');self.assertEqual(self.order['order_id'],second['order_id'])
 def test_outbox_logical_key_unique(self):
  self.enqueue()
  with self.assertRaises(sqlite3.IntegrityError):self.enqueue()
 def test_concurrent_workers_only_one_claim(self):
  import concurrent.futures
  self.enqueue()
  with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(self.store.claim_outbox,['a','b']))
  self.assertEqual(sum(x is not None for x in results),1)
 def test_uncertain_transmission_not_resent(self):
  import time
  self.enqueue();item=self.store.claim_outbox('worker');self.store.mark_transmitting(item['outbox_id'],item['lease_token']);self.store.recover_expired(now=time.time()+200)
  self.assertIsNone(self.store.claim_outbox('retry'))
  with self.store.connect() as db:self.assertEqual(db.execute("SELECT status FROM do_billing_outbox WHERE outbox_id='test'").fetchone()[0],'uncertain')
 def test_read_only_role_cannot_become_billing_writer(self):
  from do_billing.core import BillingStore,BillingError
  reader=BillingStore(self.store.db_path,writer_role='standby')
  with self.assertRaisesRegex(BillingError,'writer_not_authorized'):reader.create_order(*self.args,consent={'privacy':True})

if __name__=='__main__':unittest.main(verbosity=2)
