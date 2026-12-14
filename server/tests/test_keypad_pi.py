"""Owned keypad writes use the selected call object and a final identity guard."""
import unittest

from server.common.contracts import GatewayError
from server.pi.adapter import DBusPhoneAdapter, CALL, GATEWAY, IdentityChanged


class Phone(DBusPhoneAdapter):
    def __init__(self):
        super().__init__()
        self.identity_tracking = True
        self.sent = []
        self.state = 'active'
        self.race = False
        self.supported = True

        self.phone_level = False
        self.other_call = False

    async def gateway_path(self, _): return '/gateway'
    async def methods(self, path, interface):
        if (path, interface) == ('/gateway', GATEWAY):
            return {'SendTones'} if self.phone_level else set()
        assert (path, interface) == ('/gateway/call1', CALL)
        return {'SendTones'} if self.supported else set()

    async def _call(self, _bus, _service, path, interface, method, signature='', body=None, guard=None):
        if method == 'GetManagedObjects':
            calls = {'/gateway/call1': {CALL: {'State': self.state}}}
            if self.other_call:
                calls['/gateway/call2'] = {CALL: {'State': 'held'}}
            return [calls]
        target = ('/gateway', GATEWAY) if self.phone_level else ('/gateway/call1', CALL)
        assert (path, interface, method, signature) == (*target, 'SendTones', 's')
        if self.race:
            self.call_generations[path] = 1
        if not guard(): raise IdentityChanged()
        self.sent.append(body)
        return []


class PiKeypadTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_key_bound_to_call_and_late_replacement(self):
        phone = Phone()
        identity = ('/gateway/call1', 0)
        self.assertTrue(await phone.send_dtmf_owned('phone', 'call1', identity, '#', lambda: True))
        self.assertEqual(phone.sent, [['#']])
        phone.race = True
        self.assertFalse(await phone.send_dtmf_owned('phone', 'call1', identity, '0', lambda: True))
        self.assertEqual(phone.sent, [['#']])

    async def test_held_wrong_target_and_cancel_never_write(self):
        for case in ('held', 'target', 'cancel'):
            phone = Phone()
            identity = ('/gateway/call1', 0)
            if case == 'held': phone.state = 'held'
            if case == 'target': identity = ('/other/call1', 0)
            self.assertFalse(await phone.send_dtmf_owned('phone', 'call1', identity, '*', lambda: case != 'cancel'))
            self.assertEqual(phone.sent, [])

    async def test_phone_level_tones_need_our_call_to_be_the_only_call(self):
        identity = ('/gateway/call1', 0)
        phone = Phone()
        phone.supported = False
        with self.assertRaises(GatewayError) as error:
            await phone.send_dtmf_owned('phone', 'call1', identity, '1', lambda: True)
        self.assertEqual(error.exception.code, 'unsupported_capability')
        phone.phone_level = True
        self.assertTrue(await phone.send_dtmf_owned('phone', 'call1', identity, '1', lambda: True))
        self.assertEqual(phone.sent, [['1']])
        phone.other_call = True
        self.assertFalse(await phone.send_dtmf_owned('phone', 'call1', identity, '2', lambda: True))
        self.assertEqual(phone.sent, [['1']])
