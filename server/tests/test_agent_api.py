"""Operator keypad and transcript long poll over substitute phones/workers; no Bluetooth operations."""
import asyncio
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from server.common import voices
from server.common.api import create_app
from server.common.contracts import GatewayError
from server.common.storage import Store
from server.tests.test_console import Phones, Process, PHONE, OTHER, TASK


class KeyPhones(Phones):
    def __init__(self):
        super().__init__()
        self.keys = []

    async def call_snapshot(self, selected, call_id, identity):
        return 'active'

    async def send_dtmf_owned(self, selected, call_id, identity, digit, guard):
        if not guard():
            return False
        self.keys.append(digit)
        return True


class AgentAPITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(tempfile.gettempdir()) / 'ai-caller/agent-api-tests' / secrets.token_hex(8)
        self.phones = KeyPhones()
        self.patches = [patch.dict(os.environ, {'PHONE_VOICE_SAMPLE_DIR': str(self.root / 'samples')}), patch('os.killpg')]
        for item in self.patches:
            item.start()
        self.app = create_app(self.phones, managed=True, store=Store(self.root))
        self.runtime = self.app['conversations']
        async def spawn(item, task):
            process = Process()
            self.phones.processes[item['address']] = process
            process.stdout.feed_data(b'{"sessionStarted":true}\n{"callAnswered":true}\n')
            return process
        self.runtime.spawn = spawn
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()

    async def asyncTearDown(self):
        for process in self.phones.processes.values():
            if process.returncode is None:
                process.finish()
        await asyncio.sleep(.02)
        await self.client.close()
        for item in reversed(self.patches):
            item.stop()

    async def dial(self):
        item = await (await self.client.post('/v1/conversations', json={'address': PHONE, 'number': '+123', 'task': TASK})).json()
        async with asyncio.timeout(3):
            while self.runtime.items[item['id']]['state'] != 'active' or self.runtime.tracker(item['id']).state != 'active':
                await asyncio.sleep(.01)
        return item['id']

    def speak(self, key, seq, text):
        self.runtime.transcripts.get(self.runtime.items[key]).accept({
            'type': 'transcript.delta', 'sequence': seq, 'role': 'caller', 'eventId': f'e{seq}', 'text': text,
            'startMs': seq, 'endMs': seq + 1})

    async def wait(self, key, query):
        response = await self.client.get(f'/v1/conversations/{key}/transcript/wait?{query}')
        return response.status, await response.json()

    async def test_operator_keys_go_to_the_owned_call_only(self):
        missing = await self.client.post(f"/v1/conversations/{'a' * 32}/keypad", json={'digits': '1'})
        self.assertEqual((missing.status, await missing.json()), (404, {'error': {'code': 'conversation_not_found'}}))
        key = await self.dial()
        sent = await (await self.client.post(f'/v1/conversations/{key}/keypad', json={'digits': '0#', 'gap_ms': 500})).json()
        self.assertEqual((sent['status'], sent['submitted'], self.phones.keys), ('submitted', 2, ['0', '#']))
        self.assertNotIn('0#', str(sent))
        for body in ([], {'digits': '1', 'address': 'other'}, {'digits': 'x'}):
            rejected = await (await self.client.post(f'/v1/conversations/{key}/keypad', json=body)).json()
            self.assertEqual((rejected['status'], rejected['reason']), ('rejected', 'invalid_arguments'))
        await self.client.post(f'/v1/conversations/{key}/end')
        ended = await self.client.post(f'/v1/conversations/{key}/keypad', json={'digits': '1'})
        self.assertEqual((ended.status, await ended.json()), (409, {'error': {'code': 'conversation_not_active'}}))
        self.assertEqual(self.phones.keys, ['0', '#'])

    async def test_transcript_wait_answers_on_text_end_or_timeout(self):
        key = await self.dial()
        for query in ('timeout=x', 'timeout=-1', 'timeout=61'):
            self.assertEqual(await self.wait(key, query), (400, {'error': {'code': 'invalid_timeout'}}))
        self.assertEqual((await self.wait(key, 'after=x'))[1], {'error': {'code': 'invalid_transcript_cursor'}})
        status, empty = await self.wait(key, 'after=0&timeout=0.05')
        self.assertEqual((status, empty['events'], empty['live'], empty['gap'], empty['revision'], empty['state']),
                         (200, [], True, False, 0, 'active'))
        waiting = asyncio.create_task(self.wait(key, 'after=0&timeout=5'))
        await asyncio.sleep(.05)
        self.assertFalse(waiting.done())
        self.speak(key, 1, 'Hello')
        update = (await asyncio.wait_for(waiting, 1))[1]
        self.assertEqual((update['type'], update['conversationId'], update['revision'], [e['text'] for e in update['events']]),
                         ('transcript.update', key, 1, ['Hello']))
        self.speak(key, 2, 'again')
        self.assertEqual([e['seq'] for e in (await self.wait(key, 'after=1'))[1]['events']], [2])
        self.assertTrue((await self.wait(key, 'after=9&timeout=0'))[1]['gap'])
        # The end of the call wakes a waiting client.
        waiting = asyncio.create_task(self.wait(key, 'after=2&timeout=5'))
        await asyncio.sleep(.05)
        await self.client.post(f'/v1/conversations/{key}/end')
        final = (await asyncio.wait_for(waiting, 2))[1]
        self.assertEqual((final['live'], final['events']), (False, []))
        self.assertEqual((await self.wait(key, 'after=0&timeout=5'))[1]['state'], 'ended')

    async def test_no_dial_when_the_voice_model_cannot_start(self):
        self.runtime.spawn = self.runtime.spawn_worker
        async def unavailable():
            raise GatewayError('ai_model_unavailable', 503)
        with patch.object(self.runtime, 'preflight'), patch('server.common.conversations.check_model', unavailable):
            response = await self.client.post('/v1/conversations', json={'address': PHONE, 'number': '+123', 'task': TASK})
        self.assertEqual((response.status, await response.json()), (503, {'error': {'code': 'ai_model_unavailable'}}))
        self.assertEqual((self.phones.dials, self.runtime.line.idle(), self.runtime.items), ([], True, {}))
        # The phone gets a call while the check runs: no dial.
        async def slow():
            self.phones.current[PHONE] = [{'id': 'call7', 'state': 'incoming'}]
        with patch.object(self.runtime, 'preflight'), patch('server.common.conversations.check_model', slow):
            response = await self.client.post('/v1/conversations', json={'address': PHONE, 'number': '+123', 'task': TASK})
        self.assertEqual((response.status, await response.json()), (409, {'error': {'code': 'phone_busy'}}))
        self.assertEqual((self.phones.dials, self.runtime.line.idle()), ([], True))

    async def test_no_scan_and_no_new_pairing_during_a_call(self):
        await self.dial()
        for path, body in (('/v1/discovery', None), ('/v1/pairings', {'address': OTHER})):
            response = await self.client.post(path, json=body)
            self.assertEqual((response.status, await response.json()), (409, {'error': {'code': 'line_busy'}}), path)


class ModelCheckTests(unittest.IsolatedAsyncioTestCase):
    """The check before a dial: one model session that starts, or a stable error."""
    async def asyncSetUp(self):
        self.mode, self.started = 'started', []
        async def model(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            self.started.append((await ws.receive_json())['session'])
            if self.mode == 'binary':
                await ws.send_bytes(b'x')
            elif self.mode != 'silent':
                await ws.send_json({'type': 'session.created'})
                await ws.send_json({'type': 'error' if self.mode == 'error' else 'session.started'})
            await ws.receive()
            return ws
        app = web.Application()
        app.router.add_get('/live', model)
        self.server = TestServer(app)
        await self.server.start_server()
        self.url = str(self.server.make_url('/live')).replace('http:', 'ws:')
        self.settings = patch.object(voices, 'provider_settings', lambda: (self.url, {'Authorization': 'Bearer offline-fixture'}))
        self.settings.start()

    async def asyncTearDown(self):
        self.settings.stop()
        await self.server.close()

    async def test_started_session_passes_and_every_failure_has_one_code(self):
        await voices.check_model()
        self.assertEqual((self.started[0]['model'], self.started[0]['store']), ('gpt-live-1', False))
        for mode in ('error', 'binary', 'silent', 'refused'):
            self.mode = mode
            if mode == 'refused':
                self.url = 'ws://127.0.0.1:1/live'
            with patch.object(voices, 'MODEL_CHECK_SECONDS', .2), self.assertRaises(GatewayError) as error:
                await voices.check_model()
            self.assertEqual((error.exception.code, error.exception.status), ('ai_model_unavailable', 503), mode)
