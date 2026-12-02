"""LAN host launcher: LAN-address classification, port probing, banner."""

from __future__ import annotations

import socket

from toolkit_api import host


def test_free_port_advances_past_a_bound_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        busy = taken.getsockname()[1]
        chosen = host.free_port("127.0.0.1", busy, tries=5)
        assert chosen != busy
        assert busy < chosen <= busy + 4


def test_free_port_advances_past_an_overlapping_listener():
    # SO_REUSEADDR lets 0.0.0.0 bind beside a 127.0.0.1 listener; a connect finds it.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        busy = taken.getsockname()[1]
        assert host.free_port("0.0.0.0", busy, tries=5) != busy


def test_free_port_keeps_a_port_that_only_looks_busy():
    # A closed connection lingers in TIME_WAIT; that is not a second server.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        client = socket.create_connection(("127.0.0.1", port))
        accepted, _ = server.accept()
    accepted.close()
    client.close()
    assert host.free_port("127.0.0.1", port, tries=5) == port


def test_free_port_ipv6_host_does_not_crash():
    chosen = host.free_port("::1", 0, tries=1)
    assert isinstance(chosen, int)


def test_banner_warns_that_a_lan_bind_is_unauthenticated(capsys):
    host._print_banner("0.0.0.0", 8000, 8000, "mac.local", "192.168.1.5")
    out = capsys.readouterr().out
    assert "NO authentication" in out
    assert "EXPOSED ON THE LAN" in out
    assert "192.168.1.5" in out
    assert "mac.local" in out
