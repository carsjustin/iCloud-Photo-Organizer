"""Shared SQLite schema and cancellation contract."""

import sqlite3


class Cancelled(Exception):
    pass


def connect(path):
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    return db


def init(db):
    db.executescript("""
        CREATE TABLE assets (
          id INTEGER PRIMARY KEY, path TEXT NOT NULL, member TEXT DEFAULT '',
          name TEXT NOT NULL, size INTEGER NOT NULL, kind TEXT NOT NULL,
          sha TEXT DEFAULT '', csv_date TEXT DEFAULT '', imported TEXT DEFAULT '',
          favorite INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0, deleted INTEGER DEFAULT 0,
          match TEXT DEFAULT 'missing', embedded TEXT DEFAULT '', content_id TEXT DEFAULT '',
          pair INTEGER, duplicate INTEGER, date TEXT DEFAULT '', origin TEXT DEFAULT '',
          conflict INTEGER DEFAULT 0, warning TEXT DEFAULT '', output TEXT DEFAULT '',
          status TEXT DEFAULT '', repaired INTEGER DEFAULT 0, error TEXT DEFAULT ''
        );
        CREATE TABLE albums (album TEXT, asset INTEGER);
        CREATE TABLE issues (path TEXT, reason TEXT);
        CREATE INDEX assets_name ON assets(name COLLATE NOCASE);
        CREATE INDEX assets_sha ON assets(sha);
        CREATE INDEX assets_pair ON assets(pair);
        CREATE INDEX assets_output ON assets(output);
        CREATE INDEX albums_asset ON albums(asset);
    """)
