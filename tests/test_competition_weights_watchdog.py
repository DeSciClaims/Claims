import socket
import tempfile
from types import SimpleNamespace
import pytest
from neurons import competition_weights as service


def test_manager_notification_uses_real_datagram_socket(monkeypatch):
    # macOS sun_path is shorter than pytest's default temporary directory path.
    with tempfile.TemporaryDirectory(prefix='cw-',dir='/tmp') as directory:
        path=directory+'/notify.sock'
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as receiver:
            receiver.bind(path);receiver.settimeout(1)
            monkeypatch.setenv('NOTIFY_SOCKET',path)
            service.notify_manager('READY=1')
            assert receiver.recv(100)==b'READY=1'


def test_no_manager_is_supported(monkeypatch):
    monkeypatch.delenv('NOTIFY_SOCKET',raising=False)
    service.notify_manager('READY=1')


@pytest.mark.parametrize('outcome',[{'status':'waiting_for_interval'},TimeoutError('chain handshake')])
def test_only_a_completed_heartbeat_refreshes_watchdog(monkeypatch,outcome):
    messages=[];calls=[]
    monkeypatch.setattr(service,'notify_manager',messages.append)
    monkeypatch.setattr(service.time,'sleep',lambda seconds:None)
    def step(**kwargs):
        calls.append(kwargs)
        if len(calls)>1:raise KeyboardInterrupt
        assert messages==['READY=1']  # no watchdog ping while the call is in flight
        if isinstance(outcome,Exception):raise outcome
        return outcome
    assert service.run_heartbeat(SimpleNamespace(step=step),audit_only=False,once=False,poll_seconds=60)==0
    assert messages==(['READY=1'] if isinstance(outcome,Exception) else ['READY=1','WATCHDOG=1'])


def test_one_off_audit_cannot_signal_live_manager(monkeypatch):
    messages=[];monkeypatch.setattr(service,'notify_manager',messages.append)
    heartbeat=SimpleNamespace(step=lambda **kwargs:{'status':'audit_only'})
    assert service.run_heartbeat(heartbeat,audit_only=True,once=True,poll_seconds=60)==0
    assert messages==[]
