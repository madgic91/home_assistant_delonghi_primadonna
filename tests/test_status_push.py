"""Status frames refresh the entities at once (no wait for their poll)."""

import asyncio
import os
import sys

sys.path.append(
    os.path.abspath(
        os.path.join(
            os.path.dirname(__file__),
            "..",
            "custom_components",
        )
    )
)

from delonghi_primadonna import device as device_module  # noqa: E402
from delonghi_primadonna.const import (DEVICE_READY,  # noqa: E402
                                       DEVICE_TURNOFF)
from delonghi_primadonna.device import DelongiPrimadonna  # noqa: E402

CONFIG = {
    "mac": "00:11:22:33:44:55",
    "model": "TEST",
    "name": "TEST",
}


def make_device(monkeypatch):
    device = DelongiPrimadonna(CONFIG, None)

    async def no_event(_value):
        return None

    monkeypatch.setattr(device, "_event_trigger", no_event)
    return device


async def test_new_status_frame_calls_listeners(monkeypatch):
    device = make_device(monkeypatch)
    calls = []
    device.add_listener(lambda: calls.append(device.switches.is_on))

    await device._handle_data(None, bytes(DEVICE_TURNOFF))
    await device._handle_data(None, bytes(DEVICE_READY))

    assert calls == [False, True]


async def test_identical_frame_does_not_call_listeners_again(monkeypatch):
    device = make_device(monkeypatch)
    calls = []
    device.add_listener(lambda: calls.append(1))

    await device._handle_data(None, bytes(DEVICE_READY))
    await device._handle_data(None, bytes(DEVICE_READY))

    assert calls == [1]


async def test_removed_listener_is_not_called(monkeypatch):
    device = make_device(monkeypatch)
    calls = []
    remove = device.add_listener(lambda: calls.append(1))
    remove()

    await device._handle_data(None, bytes(DEVICE_READY))

    assert calls == []


async def test_failing_listener_does_not_stop_the_others(monkeypatch):
    device = make_device(monkeypatch)
    calls = []

    def broken():
        raise RuntimeError("boom")

    device.add_listener(broken)
    device.add_listener(lambda: calls.append(1))

    await device._handle_data(None, bytes(DEVICE_READY))

    assert calls == [1]


def test_status_is_requested_every_few_seconds():
    from delonghi_primadonna import sensor

    scan = sensor.SCAN_INTERVAL.total_seconds()
    assert scan <= 5
    # Below the scan interval, or a slightly early poll is throttled away.
    assert device_module.STATUS_UPDATE_INTERVAL < scan


class FakeClient:
    """BLE client whose status request is answered after a short delay."""

    def __init__(self, device, answer=True):
        self.device = device
        self.answer = answer
        self.writes = []

    async def read_gatt_char(self, _uuid):
        return b"TEST"

    async def write_gatt_char(self, _uuid, data):
        self.writes.append(bytes(data))
        if self.answer:
            async def reply():
                await asyncio.sleep(0.05)
                await self.device._handle_data(None, bytes(DEVICE_READY))
            asyncio.get_running_loop().create_task(reply())


def with_client(monkeypatch, answer=True):
    device = make_device(monkeypatch)
    client = FakeClient(device, answer)

    async def connect():
        device._client = client

    monkeypatch.setattr(device, "_connect", connect)
    device._profiles_loaded = True
    return device, client


async def test_status_request_keeps_the_lock_until_the_reply(monkeypatch):
    """A command sent while the machine answers a status request is lost.

    Every statistics read timed out because it went out right after the
    status request; the next command must wait for the status reply.
    """
    device, _ = with_client(monkeypatch)

    await device.get_device_name()

    assert device.switches.is_on is True
    assert device._status_reply is None


async def test_status_request_gives_up_without_a_reply(monkeypatch):
    monkeypatch.setattr(device_module, "STATUS_REPLY_TIMEOUT", 0.05)
    device, client = with_client(monkeypatch, answer=False)

    await asyncio.wait_for(device.get_device_name(), 1)

    assert client.writes
    assert not device._lock.locked()
    assert device._status_reply is None
