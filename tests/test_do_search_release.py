from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from flask import Flask, jsonify

ROOT = Path(__file__).resolve().parents[1]


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


route = load("route", "ops/do-search-compat/do_search_route.py")
editions = load("editions", "scripts/do_search_editions.py")

SCHEMA = """
CREATE TABLE publicaciones (id INTEGER PRIMARY KEY, fecha TEXT, edicion INTEGER, seccion TEXT,
  carpeta TEXT,cve INTEGER,url TEXT UNIQUE,titulo TEXT,texto TEXT,texto_norm TEXT,
  bytes_pdf INTEGER,creado_utc TEXT);
CREATE INDEX fecha ON publicaciones(fecha);
CREATE INDEX cve ON publicaciones(cve);
CREATE VIRTUAL TABLE publicaciones_fts USING fts5(titulo,texto,content=publicaciones,content_rowid=id);
CREATE TRIGGER fts_insert AFTER INSERT ON publicaciones BEGIN
 INSERT INTO publicaciones_fts(rowid,titulo,texto) VALUES(new.id,new.titulo,new.texto);
END;
CREATE TRIGGER fts_update AFTER UPDATE ON publicaciones BEGIN
 INSERT INTO publicaciones_fts(publicaciones_fts,rowid,titulo,texto) VALUES('delete',old.id,old.titulo,old.texto);
 INSERT INTO publicaciones_fts(rowid,titulo,texto) VALUES(new.id,new.titulo,new.texto);
END;
"""


def article(cve, title, text, day="2026-12-09", version=44619):
    return (day, version, "Judicial", "04", cve,
            f"https://www.diariooficial.interior.gob.cl/publicaciones/{cve}.pdf",
            title, text, text.lower(), 1000, day)


def create(path, articles=()):
    with sqlite3.connect(path) as db:
        db.executescript(SCHEMA)
        db.executemany(editions.UPSERT, articles)


def evidence(raw, day, cves, complete=True):
    path = raw / day / "articulos.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"ediciones": [44619], "coverage_complete": complete,
                               "esperados": len(cves),
                               "articulos": [{"edicion": 44619, "cve": cve} for cve in cves]}))


class SearchRelease(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "historico.db"
        self.status = self.root / "status.json"
        self.metrics = self.root / "metrics.db"
        self.k = next(str(n) + "K" for n in range(76123400, 76123500) if route.valid_rut(route.parse_rut(str(n) + "K")))
        self.dotted = f"{self.k[:2]}.{self.k[2:5]}.{self.k[5:8]}-K"
        a = article(2916629, "Gestión Ñuble SpA", f"RUT {self.dotted} sociedad <b>aviso</b>")
        b = article(2916630, "Empresa Arauco", f"RUT {self.k.lower()} sociedad")
        c = article(2916631, "Otro", f"Registro {self.k[:8]} - 7 no corresponde.")
        create(self.db, [a,b,c])
        self.status.write_text(json.dumps({"checked_at": time.time(), "coverage": "verified", "published": "2026-12-09"}))

    def app(self):
        app = Flask(__name__)
        app.config.update(TESTING=True, SECRET_KEY="fixture-key", DO_SEARCH_DB=self.db,
                          DO_SEARCH_STATUS=self.status, DO_SEARCH_METRICS_DB=self.metrics)
        from jinja2 import ChoiceLoader, DictLoader, FileSystemLoader
        app.jinja_loader = ChoiceLoader([
            FileSystemLoader(ROOT / "ops/do-search-compat/templates"),
            DictLoader({"partials/nav_header.html": "", "partials/legal_footer.html": "",
                        "do_payment_status.html": "{{ state.status }}"}),
        ])
        app.jinja_env.globals["csrf_token"] = lambda: "fixture"
        route.register_do_search(app)
        return app

    def test_rut_name_cve_and_status(self):
        client = self.app().test_client()
        for query in (self.k.lower(), self.dotted, self.dotted.replace("-", " - ")):
            res = client.get("/do/buscador", query_string={"q": query, "format": "json"})
            self.assertEqual(res.status_code, 200)
            items = res.json["results"]
            self.assertEqual({r["cve"] for r in items}, {2916629,2916630})
            self.assertTrue(all("<mark" in r["snippet"] for r in items))
            self.assertNotIn("<b>", " ".join(r["snippet"] for r in items))
        for query in ("Gestion Nuble", "gestión ñuble spa", "gestion nuble s.p.a.", "2916629"):
            res = client.get("/do/buscador", query_string={"q":query,"format":"json"})
            self.assertEqual(res.json["results"][0]["cve"],2916629)
        self.assertEqual(client.get("/do/buscador/estado").json["state"],"current")
        res = client.post("/do/buscador",data={"q": self.k, "_csrf_token": "fixture"})
        self.assertIn(b"Vigilar este RUT", res.data)
        self.assertIn(b"CVE: 2916629", res.data)
        self.assertIn(b"09/12/2026", res.data)
        res = client.post("/do/buscador",data={"q":"sin coincidencias aca","_csrf_token":"fixture"})
        self.assertIn(b"Sin coincidencias en el archivo consultado",res.data)
        self.status.write_text(json.dumps({"checked_at":time.time(),"published":"2026-12-10","coverage":"behind"}))
        self.assertEqual(client.get("/do/buscador/estado").status_code,503)
        self.assertIn(b"pendientes", client.get("/do/buscador").data)
        self.db.unlink()
        failed = client.get("/do/buscador?q=2916629&format=json")
        self.assertEqual(failed.status_code,503)
        self.assertTrue(failed.json["error"])

    def test_funnel_does_not_store_query_or_confirm_unmatched_order(self):
        app = self.app()
        token="a"*40

        @app.post("/api/validar_suscripcion_previa")
        def order():
            return jsonify(public_token=token), 201

        @app.get("/do/estado-pago")
        def status():
            from flask import render_template
            return render_template("do_payment_status.html", state={"status":"active","module":"diario_oficial"})

        client=app.test_client()
        self.assertEqual(client.post("/do/buscador/vigilar",data={"_csrf_token":"fixture","q":self.k}).status_code,400)
        self.assertEqual(client.post("/do/buscador/vigilar",data={"_csrf_token":"fixture"}).status_code,204)
        client.post("/api/validar_suscripcion_previa")
        client.get("/do/estado-pago?token="+"b"*40)
        with sqlite3.connect(self.metrics) as db:
            self.assertEqual(db.execute("SELECT event,total FROM funnel").fetchall(),[("radar_click",1)])
        client.get("/do/estado-pago?token="+token)
        client.get("/do/estado-pago?token="+token)
        with sqlite3.connect(self.metrics) as db:
            self.assertEqual(dict(db.execute("SELECT event,total FROM funnel")),{"radar_click":1,"signup_active":1})
        self.assertNotIn(self.k.encode(),self.metrics.read_bytes())

    def test_legacy_checkout_requires_unique_preference_and_confirmed_payment(self):
        app = self.app()
        identifiable = "https://www.mercadopago.cl/checkout/v1/redirect?pref_id=123-a1234567-1234-1234-1234-123456789012"
        shared = "https://mpago.la/shared"
        self.assertFalse(route.remember_legacy_checkout(app, {
            "registrado":False,"subscription_state":"pendiente_pago","checkout_url":shared
        }))
        with app.test_client() as client:
            @app.post("/api/validar_suscripcion_previa")
            def order():
                return jsonify(registrado=False,subscription_state="pendiente_pago",checkout_url=identifiable)
            client.post("/do/buscador/vigilar", data={"_csrf_token":"fixture"})
            client.post("/api/validar_suscripcion_previa")
        projection = self.root/"people.json"
        subscriber = {"checkout_url":identifiable, "subscription_state":"activo",
                      "payment_status":"pagado", "payment_confirmed":True,
                      "payment_reference":"opaque-reference", "rut":self.k, "nombre":"test"}
        subscriber["payment_confirmed_at"] = (datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
        projection.write_text(json.dumps([subscriber]))
        self.assertEqual(route.reconcile_legacy(self.metrics,projection),0)
        subscriber["payment_confirmed_at"] = datetime.now(timezone.utc).isoformat()
        projection.write_text(json.dumps([subscriber]))
        self.assertEqual(route.reconcile_legacy(self.metrics,projection),1)
        self.assertEqual(route.reconcile_legacy(self.metrics,projection),0)
        with sqlite3.connect(self.metrics) as db:
            self.assertEqual(dict(db.execute("SELECT event,total FROM funnel")),{"radar_click":1,"signup_active":1})
        self.assertNotIn(identifiable.encode(),self.metrics.read_bytes())
        self.assertNotIn(self.k.encode(),self.metrics.read_bytes())

    def test_delta_waits_for_expected_cves_and_is_idempotent(self):
        source, target = self.root/"source.db", self.root/"target.db"
        raw, published, cache = (self.root/x for x in ("raw","published","cache"))
        for folder in (raw,published,cache): folder.mkdir()
        old = article(2916629,"Archivo base","sociedad")
        create(source,[old])
        create(target,[old])
        editions.init(source)
        evidence(raw,"2026-12-09",[2916629])
        evidence(raw,"2026-12-10",[2920001,2920002])
        one = article(2920001,"Edición nueva","sociedad década","2026-12-10")
        with sqlite3.connect(source) as db: db.execute(editions.UPSERT,one)
        with patch.object(editions,"pull",side_effect=lambda remote,name,target,ssh:shutil.copyfile(Path(remote)/name,target)):
            editions.publish(source,raw,published)
            editions.apply(target,cache,str(published),"unused",None)
            self.assertEqual(editions.read_json(cache/"status.json")["coverage"],"behind")
            with sqlite3.connect(target) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM publicaciones").fetchone()[0],1)
            two = article(2920002,"Edición verificada","sociedad patrimonio","2026-12-10")
            with sqlite3.connect(source) as db: db.execute(editions.UPSERT,two)
            editions.publish(source,raw,published)
            editions.apply(target,cache,str(published),"unused",None)
            editions.apply(target,cache,str(published),"unused",None)
            self.assertEqual(editions.read_json(cache/"status.json")["coverage"],"verified")
            with sqlite3.connect(target) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM publicaciones").fetchone()[0],3)
                self.assertEqual(db.execute("SELECT count(*) FROM publicaciones_fts WHERE publicaciones_fts MATCH 'patrimonio'").fetchone()[0],1)
            update = article(2920002,"Edición corregida","sociedad municipal","2026-12-10")
            with sqlite3.connect(source) as db: db.execute(editions.UPSERT,update)
            editions.publish(source,raw,published)
            editions.apply(target,cache,str(published),"unused",None)
            with sqlite3.connect(target) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM publicaciones_fts WHERE publicaciones_fts MATCH 'municipal'").fetchone()[0],1)
                self.assertEqual(db.execute("SELECT count(*) FROM publicaciones_fts WHERE publicaciones_fts MATCH 'patrimonio'").fetchone()[0],0)


if __name__=="__main__":
    unittest.main()
