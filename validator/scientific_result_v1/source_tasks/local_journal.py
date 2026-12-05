"""Immutable local response spool, without a database-wide writer lock.

Supabase retains operation ownership and authoritative heads. This cache only
saves evidence and completed provider responses before their remote publication.
Legacy SQLite journals are read-only fallbacks so upgrades can resume paid work.
"""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import sqlite3
import tempfile

from .contracts import FileRef
from .store import Conflict, Store, sha


class LocalJournal(Store):
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.directory = self.root / 'response-journal-v1'
        self.legacy = self.root / 'evidence.sqlite3'
        self._mkdir(self.directory)

    def connection(self):
        raise RuntimeError('Local response spool does not own database operations')

    @staticmethod
    def _digest(value):
        if not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{64}', value):
            raise ValueError('Invalid blob hash')
        return value

    def _path(self, kind, digest):
        self._digest(digest)
        parent = self.directory / kind / digest[:2]
        self._mkdir(parent)
        return parent / digest

    def _mkdir(self, path):
        if path.is_dir():
            return
        self._mkdir(path.parent)
        path.mkdir(exist_ok=True)
        self._sync_directory(path.parent)

    @staticmethod
    def _sync_directory(path):
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _write(self, path, data, *, replace=False):
        # An immutable, already durable object needs neither another temporary
        # copy nor another fsync. Preserve collision detection and the atomic
        # create path for concurrent first writers.
        if not replace:
            try:
                existing = path.read_bytes()
            except FileNotFoundError:
                pass
            else:
                if existing != data:
                    raise ValueError('Immutable blob collision')
                return
        fd, temporary = tempfile.mkstemp(prefix='.pending-', dir=path.parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if replace:
                os.replace(temporary, path)
            else:
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    if path.read_bytes() != data:
                        raise ValueError('Immutable blob collision')
            self._sync_directory(path.parent)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def _legacy_value(self, table, column, value):
        if not self.legacy.is_file():
            return None
        # Do not set journal_mode or initialize/migrate the old database. A read
        # failure propagates: it must not be mistaken for an absent completion.
        with sqlite3.connect(self.legacy.as_uri() + '?mode=ro', uri=True, timeout=30) as c:
            return c.execute(f'SELECT {column} FROM {table} WHERE '
                             + ('sha' if table == 'blobs' else 'key') + '=?', (value,)).fetchone()

    def put_blob(self, expected, data):
        self._digest(expected)
        if sha(data) != expected:
            raise ValueError('Blob hash mismatch')
        self._write(self._path('blobs', expected), data)
        return FileRef(relative_path='blobs/' + expected, sha256=expected,
                       byte_length=len(data), media_type='application/octet-stream')

    def get_blob(self, expected):
        path = self._path('blobs', expected)
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            row = self._legacy_value('blobs', 'data', expected)
            if row is None:
                raise KeyError(expected) from None
            data = bytes(row[0])
        if sha(data) != expected:
            raise ValueError('Corrupt blob')
        return data

    put_receipt = put_blob
    get_receipt = get_blob

    def head(self, key):
        path = self._path('heads', sha(key.encode('utf-8')))
        try:
            return self._digest(path.read_text(encoding='ascii'))
        except FileNotFoundError:
            row = self._legacy_value('heads', 'sha', key)
            return self._digest(row[0]) if row else None

    @contextmanager
    def _key_lock(self, key):
        # Keep lock files: unlinking a held lock can admit a second writer.
        with self._path('locks', sha(key.encode('utf-8'))).open('a+b') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def advance(self, key, parent, child):
        self.get_blob(child)
        with self._key_lock(key):
            old = self.head(key)
            if old == child:
                return child
            if old != parent:
                raise Conflict('Stale receipt predecessor')
            self._write(self._path('heads', sha(key.encode('utf-8'))),
                        child.encode('ascii'), replace=True)
        return child
