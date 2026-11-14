"""No device is opened. The real HFP control guard wraps a native-write stand-in."""
import asyncio
import unittest
from types import SimpleNamespace

from server.mac.adapter import MacPhoneAdapter
from server.mac.hfp_control import HFPControl


def fixture():
    adapter = MacPhoneAdapter.__new__(MacPhoneAdapter)
    adapter.call_epoch = adapter.connection_epoch = adapter.control_revision = 0
    adapter.acl_closed = False
    adapter.owned_call_id = 'call1'
    call = SimpleNamespace(index=1, direction=0, number='fixture', type=129, status=0, multi_party=0)
    adapter.owned_signature = adapter.signature(call)
    sent = []
    async def execute(command, **_): sent.append(command)
    adapter.control = HFPControl(SimpleNamespace(execute_command=execute))
    async def guarded(operation, _): return await operation
    adapter.transport = SimpleNamespace(guarded=guarded, failure=None)
    async def device_path(_): return 'phone'
    async def call_info(): return [call]
    adapter.device_path, adapter.call_info = device_path, call_info
    return adapter, call, sent


class MacKeypadTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_key_and_active_state(self):
        adapter, call, sent = fixture()
        self.assertTrue(await adapter.send_dtmf_owned('phone', 'call1', adapter.owned_signature, '0', lambda: True))
        call.status = 1
        self.assertFalse(await adapter.send_dtmf_owned('phone', 'call1', adapter.owned_signature, '#', lambda: True))
        self.assertEqual(sent, ['AT+VTS=0'])

    async def test_identity_change_while_waiting_for_control_lock(self):
        adapter, _, sent = fixture()
        await adapter.control.lock.acquire()
        task = asyncio.create_task(adapter.send_dtmf_owned('phone', 'call1', adapter.owned_signature, '*', lambda: True))
        await asyncio.sleep(0)
        adapter.connection_epoch += 1
        adapter.control.lock.release()
        self.assertFalse(await task)
        self.assertEqual(sent, [])
