from contextlib import closing
from pathlib import Path
import re
import sqlite3

from flask import jsonify, render_template, request
from markupsafe import escape


def register_do_search(app):
    @app.route("/do/buscador", methods=["GET", "POST"])
    @app.route("/do/buscador/", methods=["GET", "POST"])
    def do_buscador():
        query = (request.args.get("q") or request.form.get("q") or "").strip()
        terms = re.findall(r"[a-zA-Z0-9áéíóúÁÉÍÓÚñÑ]+", query)
        fts_query = " ".join(f'"{term}"' for term in terms if len(term) >= 2)
        results = []
        error = None
        if fts_query:
            db_path = Path(app.root_path) / "data" / "do_historico.db"
            try:
                with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
                    db.row_factory = sqlite3.Row
                    rows = db.execute(
                        """
                        SELECT p.fecha, p.edicion, p.seccion, p.cve, p.url, p.titulo,
                               snippet(publicaciones_fts, 1, ?, ?, '...', 25) AS snippet
                        FROM publicaciones_fts
                        JOIN publicaciones p ON publicaciones_fts.rowid = p.id
                        WHERE publicaciones_fts MATCH ?
                        ORDER BY p.fecha DESC
                        LIMIT 25
                        """,
                        ("\x01", "\x02", fts_query),
                    )
                    for row in rows:
                        result = dict(row)
                        if result["snippet"] is not None:
                            result["snippet"] = str(escape(result["snippet"])).replace(
                                "\x01", '<mark class="hl">'
                            ).replace("\x02", "</mark>")
                        results.append(result)
            except sqlite3.Error as exc:
                app.logger.warning("Error en el buscador del Diario Oficial: %s", exc)
                error = "Ocurrió una pausa temporal al consultar el archivo histórico. Por favor intenta de nuevo."

        if request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.args.get("format") == "json":
            return jsonify(query=query, results=results, total=len(results), error=error)
        return render_template(
            "buscador_do.html", query=query, results=results, has_searched=bool(query), error=error
        )
