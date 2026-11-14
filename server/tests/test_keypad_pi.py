"""Owned keypad writes use the selected call object and a final identity guard."""
import unittest

from server.pi.adapter import DBusPhoneAdapter, CALL, IdentityChanged


class Phone(DBusPhoneAdapter):
    def __init__(self):
        super().__init__()
        self.identity_tracking = True
        self.sent = []
        self.state = 'active'
        self.race = False
        self.supported = True

    async def gateway_path(self, _): return '/gateway'
    async def methods(self, path, interface):
        assert (path, interface) == ('/gateway/call1', CALL)
        return {'SendTones'} if self.supported else set()

    async def _call(self, _bus, _service, path, interface, method, signature='', body=None, guard=None):
        if method == 'GetManagedObjects':
            return [{'/gateway/call1': {CALL: {'State': self.state}}}]
        assert (path, interface, method, signature) == ('/gateway/call1', CALL, 'SendTones', 's')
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
