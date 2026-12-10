#!/usr/bin/env python3
"""Copy the Diario Oficial search archive without moving the live SQLite inode."""

import argparse
from contextlib import closing
import fcntl
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


def copy_database(source, target):
    deadline = time.monotonic() + 210

    def progress(status, remaining, total):
        if time.monotonic() >= deadline:
            raise TimeoutError("SQLite backup timed out")

    source.backup(target, pages=4096, progress=progress, sleep=0.05)


def fingerprint(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def source_version(path):
    wal = path.with_name(path.name + "-wal")
    try:
        wal_version = fingerprint(wal)
    except FileNotFoundError:
        wal_version = None
    return [list(fingerprint(path)), list(wal_version) if wal_version and wal_version[0] else None]


def read_state(path):
    if path.exists():
        return json.loads(path.read_text())
    return None


def write_state(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value) + "\n")
    temporary.replace(path)


def coverage(db):
    return db.execute("SELECT count(*), min(fecha), max(fecha) FROM publicaciones").fetchone()


def check_archive(db):
    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite quick_check failed")
    count, oldest, latest = coverage(db)
    if not count or not latest or not db.execute("""
        SELECT 1 FROM publicaciones_fts
        JOIN publicaciones p ON p.id = publicaciones_fts.rowid
        WHERE publicaciones_fts MATCH 'sociedad' LIMIT 1
    """).fetchone():
        raise ValueError("Search index has no verified matches")
    return count, oldest, latest


def snapshot(source, archive, state):
    version = source_version(source)
    if archive.exists() and read_state(state) == version:
        return
    with tempfile.TemporaryDirectory(prefix=".snapshot-", dir=archive.parent) as folder:
        temporary = Path(folder) / archive.name
        with closing(readonly(source)) as current, closing(sqlite3.connect(temporary)) as target:
            copy_database(current, target)
            if target.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                raise ValueError("Published snapshots must be standalone")
            result = check_archive(target)
        if archive.exists():
            with closing(readonly(archive)) as previous:
                count, _, latest = coverage(previous)
            if result[0] < count or result[2] < latest:
                raise ValueError("Source archive coverage regressed")
        temporary.replace(archive)
    write_state(state, version)
    print("Snapshot verified", result)


def sync(remote, archive, live, state, ssh):
    subprocess.run(
        ["rsync", "-rt", "--timeout=90", "-e", ssh, remote, str(archive)],
        check=True, timeout=240, stdin=subprocess.DEVNULL,
    )
    archive.chmod(0o600)
    version = list(fingerprint(archive))
    live_version = source_version(live)
    if read_state(state) == [version, live_version]:
        return
    with closing(readonly(archive)) as incoming, closing(readonly(live)) as previous:
        result = check_archive(incoming)
        old_count, _, old_latest = coverage(previous)
        if old_count and (result[0] < old_count or result[2] < old_latest):
            raise ValueError("Incoming archive coverage regressed")
        incoming.execute("ATTACH DATABASE ? AS previous", (live.resolve().as_uri() + "?mode=ro",))
        missing = incoming.execute("""
            SELECT 1 FROM previous.publicaciones p
            WHERE NOT EXISTS (SELECT 1 FROM publicaciones n WHERE n.url = p.url)
              AND NOT EXISTS (
                  SELECT 1 FROM publicaciones n
                  WHERE n.cve = p.cve AND n.fecha = p.fecha AND n.texto = p.texto
              )
            LIMIT 1
        """).fetchone()
        incoming.execute("DETACH DATABASE previous")
        if missing:
            raise ValueError("Incoming archive would lose existing publications")
        if source_version(live) != live_version:
            raise ValueError("Local archive changed during validation; retry on next run")
    with closing(readonly(archive)) as incoming, closing(sqlite3.connect(live, timeout=5)) as serving:
        copy_database(incoming, serving)
        if coverage(serving) != result:
            raise ValueError("Live archive verification failed")
    write_state(state, [version, source_version(live)])
    print("Search archive applied", result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("snapshot", "sync"))
    parser.add_argument("live", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--remote")
    parser.add_argument("--ssh", default="ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=8")
    args = parser.parse_args()
    if args.mode == "sync" and not args.remote:
        parser.error("--remote is required for sync")
    if args.live.resolve() == args.archive.resolve():
        parser.error("live and archive must be different files")
    args.archive.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    state = args.archive.with_suffix(".state.json")
    with args.archive.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.mode == "snapshot":
            snapshot(args.live, args.archive, state)
        else:
            sync(args.remote, args.archive, args.live, state, args.ssh)


if __name__ == "__main__":
    main()
