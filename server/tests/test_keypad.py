"""Offline sequence tests. No native device, network, file, or process operations."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from server.common.keypad import Keypad


def fixture():
    session = SimpleNamespace(finishing=False, item={'callId': 'call1', 'identity': ('owned', 1)},
                              address='fixture', process=SimpleNamespace(returncode=None),
                              tracker=SimpleNamespace(state='active'), accepting=lambda: True)
    session.runtime = SimpleNamespace(line=SimpleNamespace(session=session))
    sent = []
    async def snapshot(*_):
        return 'active'
    async def send(_address, _call, _identity, digit, guard):
        if not guard():
            return False
        sent.append(digit)
        return True
    session.adapter = SimpleNamespace(call_snapshot=snapshot, send_dtmf_owned=send)
    return Keypad(session), session, sent


class KeypadTests(unittest.IsolatedAsyncioTestCase):
    async def test_order_gaps_and_redacted_results(self):
        for gap in (500, 1000):
            keypad, _, sent = fixture()
            waits = []
            async def sleep(seconds):
                waits.append((seconds, len(sent)))
            with patch('server.common.keypad.asyncio.sleep', sleep):
                result = await keypad.submit('a'*32, {'digits': '01*#', 'gap_ms': gap})
            self.assertEqual(sent, list('01*#'))
            self.assertEqual(waits, [(gap/1000, 1), (gap/1000, 2), (gap/1000, 3)])
            self.assertEqual((result['status'], result['submitted'], result['attempted']), ('submitted', 4, 4))
            self.assertNotIn('01*#', str(result))
            self.assertEqual(result['ivr_received'], 'unverified')

    async def test_single_key_default_gap_invalid_args_and_dedup(self):
        keypad, _, sent = fixture()
        with patch('server.common.keypad.asyncio.sleep', side_effect=AssertionError('No wait for one key')):
            first = await keypad.submit('a'*32, {'digits': '0'})
            self.assertEqual(await keypad.submit('a'*32, {'digits': '9'}), first)
        self.assertEqual(sent, ['0'])
        for i, args in enumerate(({'digits': 1}, {'digits': ''}, {'digits': 'A'}, {'digits':'1', 'gap_ms':True},
                                  {'digits':'1', 'gap_ms':501}, {'digits':'1', 'address':'other'}, {'digits':'1'*33})):
            result = await keypad.submit(f'{i+1:032x}', args)
            self.assertEqual(result['reason'], 'invalid_arguments')

    async def test_busy_and_cancel_in_flight_returns_unknown(self):
        keypad, session, sent = fixture()
        entered = asyncio.Event()
        async def send(_address, _call, _identity, digit, guard):
            if not guard(): return False
            sent.append(digit)
            entered.set()
            await asyncio.Event().wait()
        session.adapter.send_dtmf_owned = send
        first = asyncio.create_task(keypad.submit('a'*32, {'digits':'01'}))
        await entered.wait()
        self.assertEqual((await keypad.submit('b'*32, {'digits':'9'}))['reason'], 'busy')
        await keypad.close()
        result = await first
        self.assertEqual((result['status'], result['submitted'], result['attempted'], result['unknown_index']), ('unknown',0,1,0))
        self.assertEqual(sent, ['0'])

    async def test_cancel_before_submit_starts_is_kept_and_deduplicated(self):
        keypad, _, sent = fixture()
        # Model the buffered request/cancel order without a scheduler yield.
        pending = keypad.submit('a'*32, {'digits': '01*#', 'gap_ms': 500})
        keypad.cancel('a'*32)
        result = await pending
        self.assertEqual((result['status'], result['requested'], result['submitted'], result['attempted']),
                         ('cancelled', 4, 0, 0))
        self.assertIsNone(result['unknown_index'])
        self.assertEqual(await keypad.submit('a'*32, {'digits': '9'}), result)
        self.assertEqual(sent, [])
        self.assertIsNone(keypad.active)
        self.assertFalse(keypad.cancelled)
        self.assertEqual((await keypad.submit('b'*32, {'digits': '0'}))['status'], 'submitted')
        self.assertEqual(sent, ['0'])

    async def test_early_cancel_keeps_shared_request_budget_bounded(self):
        keypad, _, sent = fixture()
        keypad.MAX_REQUESTS = 2
        keypad.cancel('not-a-request-id')
        self.assertFalse(keypad.cancelled)
        for request_id in ('a'*32, 'a'*32, 'b'*32, 'c'*32):
            keypad.cancel(request_id)
        self.assertEqual(len(keypad.results) + len(keypad.cancelled), 2)
        self.assertEqual((await keypad.submit('a'*32, {'digits':'0'}))['status'], 'cancelled')
        self.assertEqual((await keypad.submit('b'*32, {'digits':'1'}))['status'], 'cancelled')
        self.assertEqual((await keypad.submit('c'*32, {'digits':'2'}))['reason'], 'request_limit')
        self.assertEqual(len(keypad.results) + len(keypad.cancelled), 2)
        self.assertEqual(sent, [])

    async def test_early_cancel_for_another_id_does_not_cancel_active_sequence(self):
        keypad, session, sent = fixture()
        entered, release = asyncio.Event(), asyncio.Event()
        async def send(_address, _call, _identity, digit, guard):
            if not guard(): return False
            sent.append(digit)
            entered.set()
            await release.wait()
            return True
        session.adapter.send_dtmf_owned = send
        active = asyncio.create_task(keypad.submit('a'*32, {'digits':'0'}))
        await entered.wait()
        keypad.cancel('b'*32)
        self.assertEqual((await keypad.submit('b'*32, {'digits':'1'}))['status'], 'cancelled')
        self.assertEqual((await keypad.submit('c'*32, {'digits':'2'}))['reason'], 'busy')
        release.set()
        self.assertEqual((await active)['status'], 'submitted')
        self.assertEqual(sent, ['0'])

    async def test_identity_and_lifecycle_guard_before_native_write(self):
        for change in ('owner', 'identity', 'worker', 'state', 'finish'):
            keypad, session, sent = fixture()
            original = session.adapter.send_dtmf_owned
            async def send(*args):
                if change == 'owner': session.runtime.line.session = None
                if change == 'identity': session.item['identity'] = ('other', 2)
                if change == 'worker': session.process.returncode = 1
                if change == 'state': session.tracker.state = 'held'
                if change == 'finish': session.finishing = True
                return await original(*args)
            session.adapter.send_dtmf_owned = send
            result = await keypad.submit('a'*32, {'digits':'0'})
            self.assertEqual(result['attempted'], 0)
            self.assertEqual(sent, [])

    async def test_partial_failure_and_deadline_do_not_retry(self):
        for deadline in (False, True):
            keypad, session, sent = fixture()
            async def send(_address, _call, _identity, digit, guard):
                if not guard(): return False
                sent.append(digit)
                if len(sent) > 1:
                    if deadline: await asyncio.Event().wait()
                    raise RuntimeError('private payload must not escape')
                return True
            session.adapter.send_dtmf_owned = send
            keypad.DEADLINE_SECONDS = .02
            async def sleep(_): pass
            with patch('server.common.keypad.asyncio.sleep', sleep):
                result = await keypad.submit('a'*32, {'digits':'012'})
            self.assertEqual((result['status'], result['submitted'], result['attempted']), ('unknown',1,2))
            self.assertEqual(sent, ['0','1'])
            self.assertNotIn('private', str(result))
