"""Test package. Puts src/ on the path and forbids any real network use."""

import contextlib
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

FIXTURES = Path(__file__).resolve().parent / "fixtures"

_real_connect = socket.socket.connect
_real_create_connection = socket.create_connection


def _no_network(*args, **kwargs):
    raise AssertionError("tests must not open network connections")


socket.socket.connect = _no_network
socket.create_connection = _no_network

LOOPBACK = "127.0.0.1"


@contextlib.contextmanager
def loopback_only():
    """Inside this block a test may connect to 127.0.0.1, and nowhere else.

    For the one test that runs the collector against a web server it starts
    itself. Every other address still fails, and the block ends by forbidding
    all connections again.
    """

    def check(address):
        host = address[0] if isinstance(address, tuple) else address
        if host != LOOPBACK:
            raise AssertionError(f"tests may only connect to {LOOPBACK}, not {host!r}")

    def connect(self, address):
        check(address)
        return _real_connect(self, address)

    def create_connection(address, *args, **kwargs):
        check(address)
        return _real_create_connection(address, *args, **kwargs)

    socket.socket.connect = connect
    socket.create_connection = create_connection
    try:
        yield
    finally:
        socket.socket.connect = _no_network
        socket.create_connection = _no_network
