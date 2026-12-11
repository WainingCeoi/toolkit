"""Device book permissions and stored credentials."""

from __future__ import annotations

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
