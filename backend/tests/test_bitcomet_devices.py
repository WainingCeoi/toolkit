"""Device book permissions and stored credentials."""

from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from toolkit_api.devices import DeviceBook


@pytest.fixture
def book(tmp_path):
    return DeviceBook(tmp_path / "torrents.db")


def test_a_device_file_is_not_world_readable(book):
    book.add("NAS", "192.168.1.50:19377", "admin", "hunter2")
    assert book.path.stat().st_mode & 0o077 == 0


def test_updating_without_a_password_keeps_the_stored_one(book):
    device = book.add("NAS", "192.168.1.50:19377", "admin", "hunter2")
    renamed = book.update(device.id, label="Basement NAS")
    assert renamed.label == "Basement NAS"
    assert renamed.password == "hunter2"
    assert renamed.url == "http://192.168.1.50:19377"
    assert book.get(device.id) == renamed


def test_a_locked_book_is_not_replaced_with_an_empty_database(book, monkeypatch):
    device = book.add("NAS", "192.168.1.50:19377", "admin", "pw")
    original_connect = DeviceBook._connect

    def without_waiting(self):
        conn = original_connect(self)
        conn.execute("PRAGMA busy_timeout = 0")
        return conn

    monkeypatch.setattr(DeviceBook, "_connect", without_waiting)
    with closing(sqlite3.connect(book.path)) as blocker:
        blocker.execute("BEGIN EXCLUSIVE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            DeviceBook(book.path)
        blocker.rollback()

    assert not book.path.with_name("torrents.db.corrupt").exists()
    assert DeviceBook(book.path).active().id == device.id
