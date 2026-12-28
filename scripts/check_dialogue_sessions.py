"""Storage, expiry and optimistic concurrency checks. No user or development data."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest

from qa_dev.sessions import HISTORY, SessionError, Sessions


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.now = 100
        self.store = Sessions("first", ttl=15, clock=lambda: self.now)
        self.addCleanup(self.store.close)
        self.key, self.initial = self.store.create()

    def test_isolation_expiry_and_capacity(self):
        other, _ = self.store.create()
        self.store.capacity = 2
        with self.assertRaises(SessionError):
            self.store.create()
        self.now += 3
        self.store.advance(self.key, 0, {"topic":"A"}, {"message":"a"})
        self.assertFalse(self.store.read(other).context)
        self.now += 12
        with self.assertRaises(SessionError):
            self.store.read(other)
        self.assertEqual(self.store.read(self.key).context, {"topic":"A"})
        self.now += 3
        with self.assertRaises(SessionError):
            self.store.advance(self.key, 1, {}, {})
        self.store.purge()
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM sessions").fetchone()[0], 0)

    def test_window_reset_and_delete(self):
        for i in range(HISTORY+4):
            snap = self.store.advance(self.key, i, {"topic":"private"}, {"n":i})
        self.assertEqual(len(snap.history), HISTORY)
        self.assertEqual(snap.history[0], {"n":4})
        after = self.store.advance(self.key, snap.revision, {}, None)
        self.assertEqual((after.context, after.history), ({}, []))
        self.assertEqual(after.revision, snap.revision+1)
        self.store.delete(self.key)
        with self.assertRaises(SessionError):
            self.store.read(self.key)

    def test_only_one_writer_wins(self):
        def submit(n):
            try:
                return self.store.advance(self.key, 0, {}, {"n":n}).revision
            except SessionError as e:
                return e.status
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(submit, (1,2))), [1,409])
        self.assertEqual(len(self.store.read(self.key).history), 1)

    def test_restart_and_release_lock(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"turns.sqlite3"
            first = Sessions("v1", path)
            key, _ = first.create()
            first.advance(key, 0, {}, {"n":1})
            first.close()
            self.assertNotIn(key.encode(), path.read_bytes())
            reader = Sessions("v1", path)
            self.assertEqual(reader.read(key).history, [{"n":1}])
            reader.close()
            changed = Sessions("v2", path)
            try:
                with self.assertRaisesRegex(SessionError, "版本"):
                    changed.read(key)
                changed.delete(key)
            finally:
                changed.close()
