"""Run all tests with outbound socket connections disabled. No API credits can be used."""
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


def blocked(*args, **kwargs):
    raise AssertionError('Offline suite forbids outbound connections; use a mocked transport')


original_connect = socket.socket.connect
def guarded_connect(sock, address):
    # Windows implements socketpair with a private loopback connect for asyncio.
    caller = sys._getframe(1)
    if caller.f_code.co_name == '_fallback_socketpair' and caller.f_globals.get('__name__') == 'socket':
        return original_connect(sock,address)
    return blocked(sock,address)


if __name__ == '__main__':
    with patch.object(socket.socket,'connect',guarded_connect), patch.object(socket.socket,'connect_ex',blocked), patch('socket.create_connection',blocked):
        suite=unittest.defaultTestLoader.discover(str(Path(__file__).parent),pattern='test_*.py')
        result=unittest.TextTestRunner(verbosity=2).run(suite)
        raise SystemExit(not result.wasSuccessful())
