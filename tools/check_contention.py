"""Optional SQLite contention exercise using a new private directory and no real project."""

import argparse
import json
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from multiprocessing import get_context
from pathlib import Path
from sqlite3 import Error as SQLiteError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workmesh.state import connect


def exercise(job):
    path, worker, attempts = job
    errors = Counter()
    for i in range(attempts):
        try:
            with closing(connect(path, False)) as db:
                db.execute("SELECT id FROM mail LIMIT 5").fetchall()
                if i % 7 == 0:
                    db.execute(
                        "INSERT OR REPLACE INTO cache VALUES(?, '{}', ?)", (f"writer:{worker}", i)
                    )
        except (OSError, SQLiteError) as exc:
            errors[getattr(exc, "sqlite_errorname", type(exc).__name__)] += 1
    return errors


def main(attempts):
    workers = 8
    with tempfile.TemporaryDirectory(prefix="workmesh-contention-") as tmp:
        path = Path(tmp) / "ledger.db"
        jobs = [(path, i, attempts) for i in range(workers)]
        errors = Counter()
        with ProcessPoolExecutor(workers, mp_context=get_context("spawn")) as pool:
            for counts in pool.map(exercise, jobs):
                errors.update(counts)
        with closing(connect(path, False)) as db:
            integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
            saved = dict(db.execute("SELECT key, seen FROM cache WHERE key GLOB 'writer:*'"))
            last = (attempts - 1) // 7 * 7
            writers = sum(saved.get(f"writer:{i}") == last for i in range(workers))
        print(
            json.dumps(
                {
                    "opens": attempts * workers,
                    "writers": writers,
                    "errors": errors,
                    "integrity": integrity,
                }
            )
        )
        return int(bool(errors) or writers != workers or integrity != "ok")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--attempts", type=int, default=1500, help="Opens per worker")
    options = parser.parse_args()
    if not 1 <= options.attempts <= 20000:
        parser.error("Choose 1–20,000 opens per worker")
    raise SystemExit(main(options.attempts))
