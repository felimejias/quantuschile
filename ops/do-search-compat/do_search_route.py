from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
import unicodedata
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from flask import abort, jsonify, render_template, request, session, template_rendered
from markupsafe import escape

ZONE = ZoneInfo("America/Santiago")
TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
RUT = re.compile(r"([0-9]{1,2})[.\s]*([0-9]{3})[.\s]*([0-9]{3})\s*(?:[-‐‑–−]\s*)?([0-9kK])")
LEGAL_SUFFIX = re.compile(r"(?:\bspa|\bltda|\bs\s+a|\bsa|\bs\s+p\s+a|\beirl|\be\s+i\s+r\s+l)$")
OFFICIAL_HOSTS = {"www.diariooficial.interior.gob.cl", "diariooficial.interior.gob.cl",
                  "www.diariooficial.cl", "diariooficial.cl", "www.diarioficial.cl", "diarioficial.cl"}
PAGE_SIZE = 25
SCANS = 200
HANDOFF_KEY = "do_search_radar"
STAGES = {"search_with_results", "search_no_results", "radar_click", "signup_active"}


def fold(text):
    return "".join(c for c in unicodedata.normalize("NFD", text.casefold())
                   if not unicodedata.combining(c))


def parse_rut(query):
    match = RUT.fullmatch(query)
    if match:
        a, b, c, dv = match.groups()
        return a, b, c, dv.upper()
    return None


def valid_rut(rut):
    a, b, c, dv = rut
    remainder = 11 - sum(int(d) * (2 + i % 6) for i, d in enumerate(reversed(a+b+c))) % 11
    return dv == {11: "0", 10: "K"}.get(remainder, str(remainder))


def search_plan(query, rut):
    if rut:
        a, b, c, dv = rut
        expressions = sorted({
            f'"{a}{first}{b}{second}{c}{last}{dv}"'
            for first in ("", " ") for second in ("", " ") for last in ("", " ")
        })
        exact = re.compile(rf"(?<!\w){a}[.\s]*{b}[.\s]*{c}\s*(?:[-‐‑–−]\s*)?{dv}(?!\w)", re.IGNORECASE)
        return [("rut", " OR ".join(expressions))], exact
    terms = TOKEN.findall(fold(query))
    if not terms:
        return [], None
    if len(terms) == 1 and re.fullmatch(r"[0-9]{6,7}", terms[0]):
        return [("cve", terms[0])], None
    phrase = " ".join(terms)
    base = LEGAL_SUFFIX.sub("", phrase).strip() or phrase
    plans = [("fts", '"' + phrase + '"')]
    if base != phrase:
        plans.append(("fts", '"' + base + '"'))
    if len(base.split()) > 1:
        plans.append(("fts", " AND ".join(f'"{term}"' for term in base.split())))
    return plans, None


def official_url(value):
    parts = urlsplit(value or "")
    if parts.scheme == "https" and parts.netloc.lower() in OFFICIAL_HOSTS and parts.path.lower().endswith(".pdf"):
        return value
    return None


def official_article_url(row):
    direct = official_url(row["url"])
    if direct:
        return direct
    if re.fullmatch(r"\d+[A-Za-z-]*", str(row["edicion"])) and re.fullmatch(r"\d+", str(row["cve"])):
        path = row["fecha"].replace("-", "/")
        if re.fullmatch(r"\d{4}/\d{2}/\d{2}", path) and re.fullmatch(r"\d{2}", str(row["carpeta"])):
            return f'https://www.diariooficial.interior.gob.cl/publicaciones/{path}/{row["edicion"]}/{row["carpeta"]}/{row["cve"]}.pdf'
    return None


def excerpt(text, match):
    if not match:
        return ""
    start, end = match.span()
    return ("…" if start > 95 else "") + str(escape(text[max(0, start-95):start])) + (
        '<mark class="hl">' + str(escape(match.group())) + "</mark>"
    ) + str(escape(text[end:end+120])) + ("…" if len(text) > end+120 else "")


def search(db, query, rut):
    plans, exact_rut = search_plan(query, rut)
    results = {}
    incomplete = False
    for mode, value in plans:
        if mode == "cve":
            rows = db.execute(
                "SELECT p.*, NULL AS snippet FROM publicaciones p WHERE p.cve = ? ORDER BY p.fecha DESC, p.id DESC LIMIT ?",
                (int(value), PAGE_SIZE),
            )
        else:
            limit = SCANS if exact_rut else PAGE_SIZE
            rows = db.execute("""
                WITH recent AS MATERIALIZED (
                    SELECT p.id, p.fecha FROM publicaciones_fts AS f
                    JOIN publicaciones AS p ON p.id=f.rowid
                    WHERE publicaciones_fts MATCH ?
                    ORDER BY p.fecha DESC, p.id DESC LIMIT ?
                )
                SELECT p.id,p.fecha,p.edicion,p.seccion,p.cve,p.url,p.titulo,p.carpeta,
                       CASE WHEN ? THEN p.texto ELSE NULL END AS texto,
                       snippet(publicaciones_fts, 1, char(1), char(2), '…', 24) AS snippet
                FROM recent CROSS JOIN publicaciones p ON p.id=recent.id
                CROSS JOIN publicaciones_fts f ON f.rowid=p.id
                WHERE publicaciones_fts MATCH ?
                ORDER BY recent.fecha DESC, recent.id DESC
            """, (value, limit + 1, bool(exact_rut), value))
        for index, row in enumerate(rows):
            if exact_rut and index >= SCANS:
                incomplete = True
                break
            identity = (row["fecha"], row["cve"]) if row["cve"] else (row["fecha"], row["id"])
            if identity in results:
                continue
            if exact_rut:
                context = row["texto"] or ""
                match = exact_rut.search(context)
                if not match:
                    context = row["titulo"] or ""
                    match = exact_rut.search(context)
                if not match:
                    continue
                snippet = excerpt(context, match)
            elif mode == "cve":
                text = row["texto"] or ""
                snippet = excerpt(text, re.search(rf"(?<!\d){value}(?!\d)", text))
            else:
                snippet = str(escape(row["snippet"] or "")).replace("\x01", '<mark class="hl">').replace("\x02", "</mark>")
            result = {key: row[key] for key in ("fecha", "edicion", "seccion", "cve", "titulo")}
            result.update(snippet=snippet, url=official_article_url(row))
            results[identity] = result
            if len(results) == PAGE_SIZE:
                return list(results.values()), True
    return list(results.values()), incomplete


def read_coverage(db, manifest_path):
    start = db.execute("SELECT min(fecha) FROM publicaciones").fetchone()[0]
    end = db.execute("SELECT max(fecha) FROM publicaciones").fetchone()[0]
    if not end or not db.execute("SELECT 1 FROM publicaciones_fts WHERE publicaciones_fts MATCH 'sociedad' LIMIT 1").fetchone():
        raise sqlite3.DatabaseError("search index unavailable")
    coverage = {"from": start, "through": end, "state": "unverified"}
    try:
        state = json.loads(manifest_path.read_text())
    except (OSError, ValueError):
        return coverage
    expected = state.get("published")
    coverage["published"] = expected
    if not state.get("checked_at") or time.time() - state["checked_at"] > 5400:
        return coverage
    if state.get("coverage") == "behind" or (expected and end < expected):
        coverage["state"] = "behind"
    elif expected and state.get("coverage") == "verified":
        coverage["state"] = "current"
    return coverage


def metrics_path(app):
    return Path(app.config.get("DO_SEARCH_METRICS_DB", Path(app.root_path) / "data/.do-search-metrics/events.db"))


def add_total(db, day, event):
    assert event in STAGES
    db.execute("""CREATE TABLE IF NOT EXISTS funnel(
        day TEXT NOT NULL, event TEXT NOT NULL, total INTEGER NOT NULL, PRIMARY KEY(day,event))""")
    db.execute("""INSERT INTO funnel VALUES (?, ?, 1)
        ON CONFLICT(day,event) DO UPDATE SET total=total+1""", (day, event))


def increment(app, event):
    path = metrics_path(app)
    try:
        path.parent.mkdir(mode=0o700, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=0.15)) as db, db:
            add_total(db, datetime.now(ZONE).date().isoformat(), event)
        return True
    except (OSError, sqlite3.Error):
        app.logger.warning("No se pudo actualizar el contador del buscador")
        return False


def order_fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()


def legacy_fingerprint(checkout):
    if not isinstance(checkout, str):
        return None
    try:
        parts = urlsplit(checkout)
    except ValueError:
        return None
    if (parts.scheme != "https" or parts.netloc not in {"www.mercadopago.cl", "mercadopago.cl"}
            or parts.path.rstrip("/") != "/checkout/v1/redirect"):
        return None
    ids = parse_qs(parts.query).get("pref_id", [])
    if len(ids) != 1 or not re.fullmatch(r"[0-9]+-[0-9a-fA-F-]{24,64}", ids[0]):
        return None
    return order_fingerprint(ids[0])


def remember_legacy_checkout(app, payload):
    if payload.get("registrado") is not False or payload.get("subscription_state") != "pendiente_pago":
        return False
    digest = legacy_fingerprint(payload.get("checkout_url"))
    if not digest:
        return False
    try:
        path = metrics_path(app)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=0.2)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS pending_checkout (digest TEXT PRIMARY KEY, created_at REAL)")
            db.execute("INSERT OR IGNORE INTO pending_checkout VALUES (?,?)", (digest, time.time()))
        return True
    except (OSError, sqlite3.Error):
        app.logger.warning("No se pudo registrar la referencia anónima del Radar")
        return False


def reconcile_legacy(metrics, projection):
    if not metrics.is_file() or not projection.is_file():
        return 0
    cutoff = time.time() - 7 * 86400
    with closing(sqlite3.connect(metrics, timeout=5)) as db, db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='pending_checkout'").fetchone():
            return 0
        pending = dict(db.execute("SELECT digest,created_at FROM pending_checkout WHERE created_at>=?", (cutoff,)))
        if not pending:
            db.execute("DELETE FROM pending_checkout WHERE created_at<?", (cutoff,))
            return 0
        # Read the existing billing projection. Only the aggregate and an opaque checkout
        # digest are ever written to the search metrics database.
        people = json.loads(projection.read_text())
        verified = {}
        for person in people:
            digest = legacy_fingerprint(person.get("checkout_url"))
            if (digest not in pending or person.get("subscription_state") != "activo"
                    or person.get("payment_status") != "pagado"
                    or person.get("payment_confirmed") is not True or not person.get("payment_reference")):
                continue
            try:
                paid_at = datetime.fromisoformat(person["payment_confirmed_at"])
            except (KeyError, ValueError, TypeError):
                continue
            if paid_at.timestamp() >= pending[digest] - 1:
                verified[digest] = paid_at.astimezone(ZONE).date().isoformat()
        db.execute("DELETE FROM pending_checkout WHERE created_at<?", (cutoff,))
        counted = 0
        for digest, day in verified.items():
            if db.execute("DELETE FROM pending_checkout WHERE digest=?", (digest,)).rowcount:
                add_total(db, day, "signup_active")
                counted += 1
        return counted


def register_do_search(app):
    archive = Path(app.config.get("DO_SEARCH_DB", Path(app.root_path) / "data/do_historico.db"))
    manifest = Path(app.config.get("DO_SEARCH_STATUS", Path(app.root_path) / "data/.do-search-editions/status.json"))

    @app.route("/do/buscador", methods=["GET", "POST"])
    @app.route("/do/buscador/", methods=["GET", "POST"])
    def do_buscador():
        query = (request.args.get("q") or request.form.get("q") or "").strip()
        wants_json = request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.args.get("format") == "json"
        results, coverage, error, incomplete = [], None, None, False
        status = 200
        rut = parse_rut(query)
        if len(query) > 180 or len(TOKEN.findall(query)) > 16:
            status, error = 400, "Ingresa un RUT, nombre, razón social o CVE de hasta 180 caracteres."
        else:
            try:
                with closing(sqlite3.connect(archive.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
                    db.row_factory = sqlite3.Row
                    coverage = read_coverage(db, manifest)
                    if query:
                        results, incomplete = search(db, query, rut)
            except (sqlite3.Error, OSError):
                app.logger.warning("El índice del buscador del Diario Oficial no está disponible")
                status, error = 503, "El archivo está temporalmente indisponible. Intenta de nuevo más tarde."
        if query and status == 200 and not wants_json:
            increment(app, "search_with_results" if results else "search_no_results")

        if wants_json:
            response = jsonify(query=query, results=results, total=len(results), error=error,
                               coverage=coverage, limited=incomplete)
        else:
            formatted = f"{rut[0]}.{rut[1]}.{rut[2]}-{rut[3]}" if rut and valid_rut(rut) else None
            response = app.make_response(render_template(
                "buscador_do.html", query=query, results=results, has_searched=bool(query),
                error=error, coverage=coverage, limited=incomplete, watch_rut=formatted,
            ))
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response, status

    @app.get("/do/buscador/estado")
    def do_search_health():
        try:
            with closing(sqlite3.connect(archive.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
                coverage = read_coverage(db, manifest)
        except (sqlite3.Error, OSError):
            return jsonify(state="unavailable"), 503
        return jsonify(coverage), 200 if coverage["state"] == "current" else 503

    @app.post("/do/buscador/vigilar")
    def do_search_click():
        # The portal's normal CSRF guard applies to this endpoint.
        if set(request.form) != {"_csrf_token"}:
            abort(400)
        if increment(app, "radar_click"):
            session[HANDOFF_KEY] = {"at": int(time.time())}
        return "", 204

    @app.after_request
    def bind_radar_order(response):
        if request.method != "POST" or request.path != "/api/validar_suscripcion_previa" or not response.is_json:
            return response
        handoff = session.get(HANDOFF_KEY)
        if (handoff and not handoff.get("order") and time.time() - handoff["at"] < 86400
                and response.status_code in (200, 201)):
            payload = response.get_json(silent=True) or {}
            token = payload.get("public_token")
            if isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
                session[HANDOFF_KEY] = {**handoff, "order": order_fingerprint(token)}
            elif remember_legacy_checkout(app, payload):
                session.pop(HANDOFF_KEY, None)
        return response

    @template_rendered.connect_via(app)
    def count_radar_signup(sender, template, context, **extra):
        if template.name != "do_payment_status.html" or request.path != "/do/estado-pago":
            return
        state = context.get("state") or {}
        handoff = session.get(HANDOFF_KEY) or {}
        token = re.split(r"[^A-Za-z0-9_-]", request.args.get("token", ""))[0]
        if (state.get("status") == "active" and state.get("module") == "diario_oficial"
                and time.time() - handoff.get("at", 0) < 86400
                and handoff.get("order") == order_fingerprint(token)
                and increment(sender, "signup_active")):
            session.pop(HANDOFF_KEY, None)
