"""Short-lived dialogue state. Only the opaque client token can address a session."""
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from secrets import token_urlsafe
import sqlite3
from threading import Lock
from time import time

CHINA = timezone(timedelta(hours=8))
HISTORY = 16


class SessionError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Snapshot:
    release_id: str
    as_of: str
    revision: int
    expires_at: int
    context: dict
    history: list

    def public(self):
        return asdict(self)


def token_key(token):
    return sha256(token.encode("utf-8")).hexdigest()


class Sessions:
    """One short transaction per operation. No transaction spans a retrieval or model call."""

    def __init__(self, release, path=":memory:", *, ttl=3600, clock=time, capacity=128):
        self.release, self.ttl, self.clock, self.capacity = release, ttl, clock, capacity
        self.lock = Lock()
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=0.5)
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.execute("""
          CREATE TABLE IF NOT EXISTS sessions(
            id TEXT PRIMARY KEY, release TEXT NOT NULL, as_of TEXT NOT NULL,
            revision INTEGER NOT NULL, expires INTEGER NOT NULL, payload TEXT NOT NULL
          )""")
        self.purge()

    def close(self):
        with self.lock:
            self.db.close()

    def purge(self):
        with self.lock, self.db:
            self.db.execute("DELETE FROM sessions WHERE expires<=?", (int(self.clock()),))

    def create(self):
        token = token_urlsafe(32)
        now = int(self.clock())
        day = datetime.fromtimestamp(now, CHINA).date().isoformat()
        with self.lock, self.db:
            self.db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            if self.db.execute("SELECT count(*) FROM sessions").fetchone()[0] >= self.capacity:
                raise SessionError(429, "会话已满，请稍后重试。")
            self.db.execute("INSERT INTO sessions VALUES(?,?,?,?,?,?)",
                            (token_key(token), self.release, day, 0, now+self.ttl, '[{},[]]'))
        return token, Snapshot(self.release, day, 0, now+self.ttl, {}, [])

    def _read(self, key, now, revision):
        row = self.db.execute(
            "SELECT release,as_of,revision,expires,payload FROM sessions WHERE id=? AND expires>?",
            (key, now)).fetchone()
        if row is None:
            raise SessionError(404, "会话不存在或已过期，请开启新会话。")
        if row[0] != self.release:
            raise SessionError(409, "资料版本已更新，请开启新会话。")
        if revision is not None and row[2] != revision:
            raise SessionError(409, "对话已更新，请刷新后再发送。")
        return Snapshot(*row[:4], *json.loads(row[4]))

    def read(self, token, revision=None):
        # _read excludes expired sessions. Purging on a read would also require a write lock.
        with self.lock:
            return self._read(token_key(token), int(self.clock()), revision)

    def advance(self, token, revision, context, turn):
        """Compare and swap after retrieval. A reset removes the complete dialogue payload."""
        key = token_key(token)
        with self.lock, self.db:
            now = int(self.clock())
            self.db.execute("BEGIN IMMEDIATE")
            current = self._read(key, now, revision)
            history = [] if turn is None else (current.history + [turn])[-HISTORY:]
            context = {} if turn is None else context
            payload = json.dumps([context, history], ensure_ascii=False, allow_nan=False)
            self.db.execute("UPDATE sessions SET revision=?,expires=?,payload=? WHERE id=?",
                            (revision+1, now+self.ttl, payload, key))
            return self._read(key, now, revision+1)

    def delete(self, token):
        with self.lock, self.db:
            self.db.execute("DELETE FROM sessions WHERE id=?", (token_key(token),))
