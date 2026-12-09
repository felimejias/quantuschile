import unittest,tempfile,sqlite3,pathlib,sys,json
from unittest.mock import patch
from datetime import datetime
ROOT=pathlib.Path(__file__).resolve().parent;sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'candidate'))
from test_resilience import module
import do_standby_snapshot as snap
import do_publication_calendar as cal
recovery=module('recovery',ROOT/'candidate/scripts/do_recovery.py')
class FollowupTests(unittest.TestCase):
 def test_observation_keeps_seven_days_at_five_minute_cadence(self):
  import time
  with tempfile.TemporaryDirectory() as d:
   now=time.time();path=pathlib.Path(d)/'data/do_resilience/oracle.json'
   cal.atomic_json(path,{'started_at':now-7*86400,'history':[{'at':now-i*300,'ok':True} for i in reversed(range(2017))]})
   cal.record_observation(d,'oracle',{'ok':True})
   self.assertEqual(len(json.loads(path.read_text())['history']),2018)
 def test_offload_respects_download_lock(self):
  import do_edge_archive as archive,fcntl
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d);folder=root/'data/do_ediciones/2026-12-01';folder.mkdir(parents=True)
   (root/'data/do_ediciones/2026-12-02').mkdir()
   with open(folder.parent/'.download-2026-12-01.lock','a') as lock:
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    result=archive.offload(root,keep=1)
   self.assertTrue(folder.exists());self.assertEqual(result[0]['status'],'retained_download_running')
 def test_offload_bad_receipt_retains_source(self):
  import do_edge_archive as archive
  from types import SimpleNamespace
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d);folder=root/'data/do_ediciones/2026-12-01';folder.mkdir(parents=True)
   (root/'data/do_ediciones/2026-12-02').mkdir()
   (folder/'articulos.json').write_text(json.dumps({'coverage_complete':True,'ediciones':['44618'],'articulos':[{'cve':100001}]}))
   def command(*args,**kwargs):return SimpleNamespace(stdout='{"verified":false}',returncode=0)
   with patch.object(archive,'publication_evidence',return_value={'status':'published','editions':['44618']}),patch.object(archive.subprocess,'run',side_effect=command):
    result=archive.offload(root,keep=1)
   self.assertTrue(folder.exists());self.assertEqual(result[0]['status'],'retained_offload_failed')
 def test_offload_network_failure_retains_source(self):
  import do_edge_archive as archive
  import subprocess
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d);folder=root/'data/do_ediciones/2026-12-01';folder.mkdir(parents=True)
   (root/'data/do_ediciones/2026-12-02').mkdir()
   (folder/'articulos.json').write_text(json.dumps({'coverage_complete':True,'ediciones':['44618'],'articulos':[]}))
   with patch.object(archive,'publication_evidence',return_value={'status':'published','editions':['44618']}),patch.object(archive.subprocess,'run',side_effect=subprocess.TimeoutExpired('ssh',15)):
    result=archive.offload(root,keep=1)
   self.assertTrue(folder.exists());self.assertEqual(result[0]['error_type'],'TimeoutExpired')
 def test_restore_with_open_wal_reader(self):
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d);src=sqlite3.connect(root/'src');src.execute('CREATE TABLE items(value)');src.execute('INSERT INTO items VALUES(2)');src.commit();src.close()
   reader=sqlite3.connect(root/'dst');reader.execute('PRAGMA journal_mode=WAL');reader.execute('CREATE TABLE items(value)');reader.execute('INSERT INTO items VALUES(1)');reader.commit()
   snap.restore_read_model(root/'src',root/'dst')
   self.assertEqual(reader.execute('SELECT value FROM items').fetchone()[0],2);reader.close()
 def test_restore_busy_leaves_committed_data_intact(self):
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d)
   for name,value in [('src',2),('dst',1)]:
    c=sqlite3.connect(root/name);c.execute('CREATE TABLE items(value)');c.execute('INSERT INTO items VALUES(?)',(value,));c.commit();c.close()
   writer=sqlite3.connect(root/'dst');writer.execute('BEGIN IMMEDIATE')
   with self.assertRaises(TimeoutError):snap.restore_read_model(root/'src',root/'dst',timeout=.1)
   writer.rollback();self.assertEqual(writer.execute('SELECT value FROM items').fetchone()[0],1);writer.close()
 def test_new_extra_edition_resets_exhausted_recovery(self):
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d);day=str(datetime.now(cal.ZONE).date())
   cal.atomic_json(root/'data/do_resilience/recovery.json',{day:{'attempts':5,'next_at':9999999999,'expected_editions':['44618']},'source_error':'old'})
   evidence={'status':'published','editions':['44618','44618-B']}
   payload={'coverage_complete':True,'ediciones':evidence['editions'],'articulos':[]}
   with patch.object(recovery,'publication_evidence',return_value=evidence),patch('do_ediciones.descargar_edicion',return_value=payload):
    result=recovery.recover('oracle',root)
   self.assertEqual(result[day]['attempts'],1);self.assertEqual(result[day]['status'],'complete')
   self.assertNotIn('source_error',json.loads((root/'data/do_resilience/recovery.json').read_text()))
if __name__=='__main__':unittest.main(verbosity=2)
