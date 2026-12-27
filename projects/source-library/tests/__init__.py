"""Test package. Puts src/ on the path and forbids any real network use."""

import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _no_network(*args, **kwargs):
    raise AssertionError("tests must not open network connections")


socket.socket.connect = _no_network
socket.create_connection = _no_network
