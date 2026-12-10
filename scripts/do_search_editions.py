#!/usr/bin/env python3
"""Publish and apply Diario Oficial search deltas by publication date."""

import argparse
from contextlib import closing
from datetime import date
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import uuid

COLUMNS = ("fecha", "edicion", "seccion", "carpeta", "cve", "url", "titulo", "texto",
           "texto_norm", "bytes_pdf", "creado_utc")
FIELD_LIST = ", ".join(COLUMNS)
UPSERT = f"""INSERT INTO publicaciones ({FIELD_LIST}) VALUES ({','.join('?' for _ in COLUMNS)})
             ON CONFLICT(url) DO UPDATE SET
             {', '.join(f'{x}=excluded.{x}' for x in COLUMNS if x != 'url')}
             WHERE {' OR '.join(f'publicaciones.{x} IS NOT excluded.{x}' for x in COLUMNS if x != 'url')}"""
SSH = "ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=10"
SHA = re.compile(r"[a-f0-9]{64}")


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def read_json(path):
    return json.loads(path.read_bytes())


def atomic(path, data, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".incoming-", delete=False) as target:
        name = Path(target.name)
        try:
            os.chmod(name, mode)
            target.write(data)
            target.flush()
            os.fsync(target.fileno())
            name.replace(path)
        finally:
            name.unlink(missing_ok=True)


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)


def init_source(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS do_search_source (generation TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS do_search_dirty (fecha TEXT PRIMARY KEY, version INTEGER NOT NULL);
        CREATE TRIGGER IF NOT EXISTS do_search_dirty_insert AFTER INSERT ON publicaciones BEGIN
            INSERT INTO do_search_dirty VALUES(NEW.fecha,1) ON CONFLICT(fecha) DO UPDATE SET version=version+1;
        END;
        CREATE TRIGGER IF NOT EXISTS do_search_dirty_update AFTER UPDATE ON publicaciones BEGIN
            INSERT INTO do_search_dirty VALUES(NEW.fecha,1) ON CONFLICT(fecha) DO UPDATE SET version=version+1;
            INSERT INTO do_search_dirty SELECT OLD.fecha,1 WHERE OLD.fecha IS NOT NEW.fecha
                ON CONFLICT(fecha) DO UPDATE SET version=version+1;
        END;
        CREATE TRIGGER IF NOT EXISTS do_search_dirty_delete AFTER DELETE ON publicaciones BEGIN
            INSERT INTO do_search_dirty VALUES(OLD.fecha,1) ON CONFLICT(fecha) DO UPDATE SET version=version+1;
        END;
    """)
    if not db.execute("SELECT 1 FROM do_search_source").fetchone():
        db.execute("INSERT INTO do_search_source VALUES (?)", (uuid.uuid4().hex,))


def raw_editions(root):
    results = {}
    for path in root.glob("*/articulos.json"):
        info = read_json(path)
        day = date.fromisoformat(path.parent.name).isoformat()
        articles = info.get("articulos") or []
        if not articles and not info.get("esperados") and not info.get("ediciones"):
            continue
        identifiers = sorted({(str(a["edicion"]), int(a["cve"])) for a in articles})
        complete = info.get("coverage_complete") is True and bool(identifiers) and len(identifiers) == info.get("esperados")
        results[day] = {"complete": complete, "cves": [list(row) for row in identifiers]}
    return results


def init(live):
    if not live.is_file():
        raise FileNotFoundError(live)
    with closing(sqlite3.connect(live, timeout=15)) as db, db:
        init_source(db)


def publish(live, raw, root, recovery=None):
    path = root / "manifest.json"
    previous = read_json(path) if path.exists() else {}
    evidence = raw_editions(raw)
    recovery_data = read_json(recovery) if recovery and recovery.exists() else {}
    if time.time() - recovery_data.get("at", 0) <= 5400:
        for day, job in recovery_data.items():
            if not isinstance(job, dict) or not job.get("expected_editions"):
                continue
            date.fromisoformat(day)
            proof = evidence.get(day, {"complete": False, "cves": []})
            have = {item[0] for item in proof["cves"]}
            evidence[day] = {**proof, "complete": proof["complete"] and set(job["expected_editions"]) <= have}
    with closing(readonly(live)) as db:
        db.execute("BEGIN")
        generation = db.execute("SELECT generation FROM do_search_source").fetchone()[0]
        if previous and previous["generation"] != generation:
            raise ValueError("Source generation changed; reseed replicas from a verified SQLite backup")
        old = previous.get("dates", {})
        versions = dict(db.execute("SELECT fecha,version FROM do_search_dirty"))
        dates = dict(old)
        for day in sorted(versions.keys() | evidence.keys()):
            prior = old.get(day, {})
            version = versions.get(day, 0)
            proof = evidence.get(day)
            # Retain the last source evidence after raw PDFs expire.
            if proof is None and prior.get("proof"):
                proof = prior["proof"]
            if prior.get("revision") == version and prior.get("proof") == proof:
                continue
            rows = db.execute(f"SELECT {FIELD_LIST} FROM publicaciones WHERE fecha=? ORDER BY url", (day,)).fetchall()
            owned = {(str(row[1]), int(row[4])) for row in rows}
            expected = {(item[0], item[1]) for item in proof["cves"]} if proof else set()
            complete = bool(proof and proof["complete"] and expected <= owned)
            gap = bool(proof and not complete)
            if prior.get("count", 0) > len(rows) or (prior.get("published") and not rows):
                raise ValueError(f"Coverage regressed for {day}; previous release retained")
            entry = {"revision": version, "proof": proof, "complete": complete, "pending": gap,
                     "count": len(rows), "published": bool(rows and not gap)}
            if rows and not gap:
                payload = gzip.compress(json_bytes(rows), compresslevel=3, mtime=0)
                digest = hashlib.sha256(payload).hexdigest()
                payload_path = root / f"{digest}.json.gz"
                if not payload_path.exists():
                    atomic(payload_path, payload)
                entry["sha256"] = digest
            dates[day] = entry
        latest = max(evidence.keys() | {day for day, entry in dates.items() if entry.get("proof")}, default=None)
        manifest = {"generation": generation, "checked_at": time.time(), "published": latest, "dates": dates,
                    "source_unverified": bool(recovery_data and
                        (time.time()-recovery_data.get("at",0) > 5400 or recovery_data.get("source_error")))}
    atomic(path, json_bytes(manifest))
    if latest and not dates[latest]["complete"]:
        print(f"Edition {latest} pending source verification", flush=True)
    elif manifest["dates"] != previous.get("dates", {}):
        print(f"Edition manifest updated. Latest verified: {latest}", flush=True)


def pull(remote, filename, target, ssh):
    subprocess.run(["rsync", "-rt", "--timeout=90", "-e", ssh,
                    f"{remote.rstrip('/')}/{filename}", str(target)], stdin=subprocess.DEVNULL,
                   check=True, timeout=150)


def apply(live, root, remote, ssh, serve):
    status = root / "status.json"
    old_status = read_json(status) if status.exists() else {}
    with tempfile.TemporaryDirectory(dir=root, prefix=".edition-") as folder:
        staging = Path(folder)
        pull(remote, "manifest.json", staging / "manifest.json", ssh)
        manifest = read_json(staging / "manifest.json")
        if not re.fullmatch(r"[a-f0-9]{32}", manifest["generation"]):
            raise ValueError("Invalid search source generation")
        if old_status and manifest["generation"] != old_status["generation"]:
            raise ValueError("Unexpected generation; verified reseed required")
        stamp = float(manifest["checked_at"])
        if not 0 <= time.time() - stamp <= 5400:
            raise ValueError("Source edition manifest is stale")
        entries = manifest["dates"]
        latest = manifest["published"]
        if latest:
            date.fromisoformat(latest)
            if latest not in entries or latest < (old_status.get("published") or latest):
                raise ValueError("Latest edition went backwards")
        for day, entry in entries.items():
            date.fromisoformat(day)
            digest = entry.get("sha256")
            if not digest:
                continue
            if not SHA.fullmatch(digest):
                raise ValueError("Invalid edition hash")
            target = root / f"{digest}.json.gz"
            if not target.exists():
                name = target.name
                pull(remote, name, staging / name, ssh)
                if hashlib.sha256((staging / name).read_bytes()).hexdigest() != digest:
                    raise ValueError(f"Edited or corrupt edition payload: {day}")
                (staging / name).replace(target)
        latest_ok = bool(latest and entries[latest]["complete"])
        with closing(sqlite3.connect(live, timeout=15)) as db, db:
            db.execute("SELECT rowid FROM publicaciones_fts WHERE publicaciones_fts MATCH 'sociedad' LIMIT 1").fetchone()
            db.execute("""CREATE TABLE IF NOT EXISTS do_search_applied (
                fecha TEXT PRIMARY KEY, digest TEXT NOT NULL)""")
            applied = dict(db.execute("SELECT fecha,digest FROM do_search_applied"))
            for day, entry in sorted(entries.items()):
                digest = entry.get("sha256")
                if not digest or applied.get(day) == digest:
                    continue
                archive = root / f"{digest}.json.gz"
                payload = archive.read_bytes()
                if hashlib.sha256(payload).hexdigest() != digest:
                    raise ValueError(f"Corrupt local edition payload: {day}")
                rows = json.loads(gzip.decompress(payload))
                if len(rows) != entry["count"] or not all(len(row)==len(COLUMNS) and row[0]==day for row in rows):
                    raise ValueError(f"Edition row count or date disagrees: {day}")
                db.executemany(UPSERT, rows)
                seen = {(str(e), int(c)) for e, c in db.execute("SELECT edicion,cve FROM publicaciones WHERE fecha=?", (day,))}
                supplied = {(str(row[1]), int(row[4])) for row in rows}
                if not supplied <= seen:
                    raise ValueError(f"Incomplete application: {day}")
                db.execute("INSERT INTO do_search_applied VALUES (?,?) ON CONFLICT(fecha) DO UPDATE SET digest=excluded.digest", (day,digest))
                print(f"Edition {day}: {len(supplied)} CVEs verified", flush=True)
            if latest_ok:
                expected = {(str(e), int(c)) for e, c in entries[latest]["proof"]["cves"]}
                present = {(str(e), int(c)) for e,c in db.execute("SELECT edicion,cve FROM publicaciones WHERE fecha=?", (latest,))}
                latest_ok = bool(expected) and expected <= present
        # Only advertise coverage after the SQLite transaction commits.
        report = {"generation": manifest["generation"], "checked_at": stamp, "published": latest,
                  "coverage": ("unverified" if manifest.get("source_unverified") and latest_ok
                               else "verified" if latest_ok else "behind")}
        atomic(status, json_bytes(report))
        if serve:
            for entry in entries.values():
                if entry.get("sha256"):
                    name = f"{entry['sha256']}.json.gz"
                    if not (serve / name).exists():
                        with tempfile.TemporaryDirectory(dir=serve) as tmp:
                            staged = Path(tmp) / name
                            shutil.copyfile(root / name, staged)
                            os.chmod(staged, 0o640)
                            staged.replace(serve / name)
            atomic(serve / "manifest.json", json_bytes(manifest), mode=0o640)
        if not latest_ok:
            print(f"WARNING: Search has not verified latest published edition {latest}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("init", "publish", "apply"))
    parser.add_argument("live", type=Path)
    parser.add_argument("root", type=Path)
    parser.add_argument("--raw", type=Path)
    parser.add_argument("--recovery", type=Path)
    parser.add_argument("--remote")
    parser.add_argument("--ssh", default=SSH)
    parser.add_argument("--serve", type=Path)
    args = parser.parse_args()
    if not args.live.is_file():
        parser.error("The historic database does not exist")
    if args.mode == "publish" and not args.raw:
        parser.error("--raw is required")
    if args.mode == "apply" and not args.remote:
        parser.error("--remote is required")
    args.root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (args.root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.mode == "init":
            init(args.live)
        elif args.mode == "publish":
            publish(args.live, args.raw, args.root, args.recovery)
        else:
            apply(args.live, args.root, args.remote, args.ssh, args.serve)


if __name__ == "__main__":
    main()
