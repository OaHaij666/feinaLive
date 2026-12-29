"""Per-installation SQLite facts. Writes never span an await or a model request."""

import json
import sqlite3
from contextlib import contextmanager
from time import time
from uuid import uuid4


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def uid():
    return uuid4().hex


class Journal:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None, timeout=1)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA secure_delete=ON;
            CREATE TABLE IF NOT EXISTS records(
                run TEXT, kind TEXT, id TEXT, revision INTEGER, data TEXT, modified REAL,
                PRIMARY KEY(run,kind,id));
            CREATE INDEX IF NOT EXISTS recent ON records(run,kind,modified);
            CREATE TABLE IF NOT EXISTS mail(
                id TEXT PRIMARY KEY, run TEXT, recipient TEXT, sender TEXT, kind TEXT,
                body TEXT, trace TEXT, cause TEXT, hop INTEGER, expires REAL, state TEXT);
            CREATE INDEX IF NOT EXISTS inbox ON mail(run,recipient,state);
            CREATE TABLE IF NOT EXISTS memories(
                id TEXT PRIMARY KEY, owner TEXT, kind TEXT, subject TEXT, value TEXT,
                source TEXT, created REAL, expires REAL, UNIQUE(owner,kind,subject,source));
            CREATE INDEX IF NOT EXISTS recall ON memories(owner,kind,subject,created);
            CREATE TABLE IF NOT EXISTS leases(resource TEXT PRIMARY KEY, run TEXT, action TEXT);
            CREATE TABLE IF NOT EXISTS meta(name TEXT PRIMARY KEY, value TEXT);
        """)
        self.db.execute("INSERT OR IGNORE INTO meta VALUES ('salt',?)", (uid(),))
        self.salt = self.db.execute("SELECT value FROM meta WHERE name='salt'").fetchone()[0]
        self.cleanup()
        # Never replay another broadcast's tasks or its authority after a restart.
        with self.atomic():
            self.db.execute(
                "UPDATE mail SET state='cancelled',body='{}' WHERE state IN ('pending','received')"
            )
            self.db.execute(
                """UPDATE records SET data=json_set(data,'$.status','cancelled','$.answer','','$.question','') WHERE kind='task' AND json_extract(data,'$.status') IN ('running','queued','sleeping','waiting_input')"""
            )

    def end(self, run):
        with self.atomic():
            self.db.execute("DELETE FROM mail WHERE run=?", (run,))
            self.db.execute(
                "DELETE FROM records WHERE run=? AND kind IN ('task','proposal')", (run,)
            )

    def cleanup(self, active_run=""):
        self.db.execute("DELETE FROM memories WHERE expires < ?", (time(),))
        self.db.execute("DELETE FROM mail WHERE expires < ?", (time() - 86400,))
        self.db.execute(
            "DELETE FROM records WHERE modified < ? AND kind='promise' AND json_extract(data,'$.status') NOT IN ('public','explain')",
            (time() - 30 * 86400,),
        )
        self.db.execute(
            "DELETE FROM records WHERE modified < ? AND kind != 'promise' AND run != ?",
            (time() - 86400, active_run),
        )

    def close(self):
        self.db.close()

    @contextmanager
    def atomic(self):
        if self.db.in_transaction:
            yield
            return
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def put(self, run, kind, key, data, expected=None):
        with self.atomic():
            prev = self.get(run, kind, key)
            revision = prev["revision"] if prev else 0
            if expected is not None and expected != revision:
                raise ValueError("记录已更新，请重新读取")
            item = dict(data, id=key, revision=revision + 1)
            self.db.execute(
                "INSERT OR REPLACE INTO records VALUES (?,?,?,?,?,?)",
                (run, kind, key, revision + 1, encode(item), time()),
            )
            return item

    def get(self, run, kind, key):
        row = self.db.execute(
            "SELECT data FROM records WHERE run=? AND kind=? AND id=?", (run, kind, key)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def commitments(self, owner):
        return [
            json.loads(r[0])
            for r in self.db.execute(
                """SELECT data FROM records WHERE run=? AND kind='promise'
            AND json_extract(data,'$.status') IN ('public','explain') ORDER BY modified DESC""",
                (owner,),
            )
        ]

    def recent(self, run, kind, limit=30):
        return [
            json.loads(r[0])
            for r in self.db.execute(
                "SELECT data FROM records WHERE run=? AND kind=? ORDER BY modified DESC LIMIT ?",
                (run, kind, limit),
            )
        ]

    def blocked(self):
        return [r[0] for r in self.db.execute("SELECT resource FROM leases")]

    def confirm(self, resource):
        self.db.execute("DELETE FROM leases WHERE resource=?", (resource,))

    def claim(self, resource, run):
        token = uid()
        try:
            self.db.execute("INSERT INTO leases VALUES (?,?,?)", (resource, run, token))
        except sqlite3.IntegrityError as e:
            raise ValueError("上次动作结果尚未确认") from e
        return token

    def settle(self, resource, token):
        self.db.execute("DELETE FROM leases WHERE resource=? AND action=?", (resource, token))

    def remember(self, owner, kind, subject, value, source, days=30):
        if not value or not subject:
            return
        self.db.execute(
            "INSERT OR REPLACE INTO memories VALUES (?,?,?,?,?,?,?,?)",
            (uid(), owner, kind, subject, value[:600], source, time(), time() + days * 86400),
        )

    def recall(self, owner, kind=None, subject=None, limit=20, *, offset=0):
        return [
            dict(r)
            for r in self.db.execute(
                """SELECT id,kind,subject,value,source,created,expires FROM memories
            WHERE owner=? AND expires>? AND (? IS NULL OR kind=?) AND (? IS NULL OR subject=?)
            ORDER BY created DESC, id LIMIT ? OFFSET ?""",
                (owner, time(), kind, kind, subject, subject, limit, offset),
            )
        ]

    def edit(self, owner, key, value=None, subject=False):
        with self.atomic():
            item = self.db.execute(
                "SELECT * FROM memories WHERE owner=? AND id=?", (owner, key)
            ).fetchone()
            if not item:
                raise ValueError("记忆已失效")
            if subject and item["kind"] != "address":
                raise ValueError("仅观众称呼支持按主体删除")
            if item["kind"] == "address" and value:
                import re

                if not re.fullmatch(r"[一-鿿A-Za-z]{1,10}", value):
                    raise ValueError("称呼限十个汉字或字母")
                self.db.execute(
                    "UPDATE memories SET value=?,created=? WHERE id=?", (value, time(), key)
                )
                return item["subject"]
            if subject:
                self.db.execute(
                    "DELETE FROM memories WHERE owner=? AND subject=?", (owner, item["subject"])
                )
            elif value:
                self.db.execute(
                    "UPDATE memories SET value=?,created=?,source=? WHERE id=?",
                    (value, time(), "manual-" + uid(), key),
                )
            else:
                self.db.execute("DELETE FROM memories WHERE id=?", (key,))
            return item["subject"]
