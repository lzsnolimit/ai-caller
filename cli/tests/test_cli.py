"""CLI commands over the real server code with substitute phones and workers. No Bluetooth, no model."""
import asyncio
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import runpy
import secrets
import tempfile
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestServer
from server.common.api import create_app
from server.common.contracts import GatewayError
from server.common.storage import Store
from server.tests.test_console import Phones, Process, PHONE, OTHER

SCRIPT = Path(__file__).resolve().parents[1] / 'ai_caller.py'
spec = importlib.util.spec_from_file_location('ai_caller', SCRIPT)
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
CLOSED = 'http://127.0.0.1:1'


class Worker(Process):
    def write(self, data):
        command = json.loads(data)
        self.commands.append(command)
        self.stdout.feed_data((json.dumps({'commandId': command['id'], 'commandStatus': 'injected'}) + '\n').encode())


class Fake(Phones):
    def __init__(self):
        super().__init__()
        self.keys, self.unpaired = [], set()
        self.kind, self.ready, self.vanish, self.fail, self.hang = 'confirmation', True, False, False, False

    async def devices(self):
        return [{'address': a, 'paired': a not in self.unpaired, 'connected': a in self.connected,
                 'name': self.names.get(a)} for a in self.current]

    async def capabilities(self):
        return {'phones': [{'address': a, 'methods': ['Dial']} for a in self.connected if self.ready]}

    async def connect(self, selected, connected):
        await super().connect(selected, connected)
        if self.vanish:
            self.current.pop(selected)

    async def pair(self, selected, key):
        if self.hang:
            await asyncio.sleep(30)
        answer = await self.pairings.ask(key, selected, self.kind, '123456' if self.kind == 'confirmation' else None)
        if not answer or self.fail:
            raise GatewayError('pairing_rejected', 409)
        self.unpaired.discard(selected)

    async def call_snapshot(self, selected, call_id, identity):
        return 'active'

    async def send_dtmf_owned(self, selected, call_id, identity, digit, guard):
        if not guard():
            return False
        self.keys.append(digit)
        return True


class CLITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(tempfile.gettempdir()) / 'ai-caller/cli-tests' / secrets.token_hex(8)
        self.phones = Fake()
        self.patches = [patch.dict(os.environ, {'PHONE_VOICE_SAMPLE_DIR': str(self.root / 'samples'),
                                                'XDG_CONFIG_HOME': str(self.root / 'config')}),
                        patch('os.killpg'), patch.object(cli, 'DEFAULT_URL', CLOSED),
                        patch.object(cli, 'POLL_SECONDS', .02), patch.object(cli, 'RECEIPT_POLL_SECONDS', .02),
                        patch.object(cli, 'SENTENCE_SECONDS', .2)]
        for item in self.patches:
            item.start()
        os.environ.pop('AI_CALLER_URL', None)
        self.app = create_app(self.phones, managed=True, store=Store(self.root / 'data'))
        self.runtime = self.app['conversations']
        self.worker = Worker
        async def spawn(item, task):
            process = self.worker()
            self.phones.processes[item['address']] = process
            process.stdout.feed_data(b'{"sessionStarted":true}\n{"callAnswered":true}\n')
            return process
        self.runtime.spawn = spawn
        self.server = TestServer(self.app)
        await self.server.start_server()
        self.url = f'http://127.0.0.1:{self.server.port}'

    async def asyncTearDown(self):
        for process in self.phones.processes.values():
            if process.returncode is None:
                process.finish()
        await asyncio.sleep(.02)
        await self.server.close()
        for item in reversed(self.patches):
            item.stop()

    async def run_cli(self, *argv, server=True, stdin=None):
        def work():
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()), \
                    patch.object(cli.sys, 'stdin', io.StringIO(stdin or '')):
                try:
                    code = cli.main([*(['--server', self.url] if server else []), *argv])
                except SystemExit as stop:
                    code = stop.code
            return code, [json.loads(line) for line in out.getvalue().splitlines()]
        code, lines = await asyncio.to_thread(work)
        return code, (lines[0] if len(lines) == 1 else lines)

    async def call(self, *extra):
        code, item = await self.run_cli('call', '+123', '--device', PHONE, '--purpose', 'p', '--outcome', 'o',
                                        *(extra or ('--context', 'Say hello.')))
        self.assertEqual(code, 0, item)
        async with asyncio.timeout(3):
            while self.runtime.items[item['id']]['state'] != 'active' or self.runtime.tracker(item['id']).state != 'active':
                await asyncio.sleep(.01)
        return item

    def speak(self, key, seq, text, role='caller'):
        self.runtime.transcripts.get(self.runtime.items[key]).accept({
            'type': 'transcript.delta', 'sequence': seq, 'role': role, 'eventId': f'e{seq}', 'text': text,
            'startMs': seq, 'endMs': seq + 1})

    # ---- gateway address ----
    async def test_gateway_errors_have_stable_codes(self):
        self.assertEqual(await self.run_cli('--server', CLOSED, 'status', server=False),
                         (1, {'error': 'gateway_unreachable', 'url': CLOSED}))
        async def text(request):
            return web.Response(text='not json', status=int(request.query.get('status', '200')))
        other = web.Application()
        other.router.add_get('/v1/console', text)
        server = TestServer(other)
        await server.start_server()
        try:
            base = f'http://127.0.0.1:{server.port}'
            self.assertEqual((await self.run_cli('--server', base, 'status', server=False))[1]['error'], 'gateway_unreachable')
            def bad():
                return cli.Gateway(base).request('GET', '/v1/console?status=502')
            with self.assertRaises(cli.Failure) as failure:
                await asyncio.to_thread(bad)
            self.assertEqual((failure.exception.code, failure.exception.detail), ('http_502', {'status': 502}))
        finally:
            await server.close()
        self.assertEqual(await self.run_cli('status', '--bad-option'), (2, []))

    async def test_server_address_is_checked_saved_and_ordered(self):
        path = self.root / 'config/ai-caller/cli.json'
        code, shown = await self.run_cli('server', server=False)
        self.assertEqual((code, shown), (0, {'server': CLOSED, 'source': 'default', 'reachable': False, 'file': str(path)}))
        self.assertEqual(await self.run_cli('server', 'ftp://host', server=False), (1, {'error': 'invalid_server_url'}))
        self.assertEqual((await self.run_cli('server', self.url + '/path', server=False))[1], {'error': 'invalid_server_url'})
        self.assertEqual((await self.run_cli('server', CLOSED, server=False))[1]['error'], 'gateway_unreachable')
        self.assertFalse(path.exists())
        code, saved = await self.run_cli('server', self.url + '/', server=False)
        self.assertEqual((saved['server'], saved['source'], saved['reachable']), (self.url, 'saved', True))
        self.assertEqual(json.loads(path.read_text()), {'server': self.url})
        self.assertEqual((await self.run_cli('status', server=False))[0], 0)
        self.assertEqual((await self.run_cli('server'))[1]['source'], 'option')
        with patch.dict(os.environ, {'AI_CALLER_URL': CLOSED + '/'}):
            self.assertEqual((await self.run_cli('server', server=False))[1],
                             {'server': CLOSED, 'source': 'environment', 'reachable': False, 'file': str(path)})
        path.write_text('[]')
        self.assertEqual((await self.run_cli('server', server=False))[1]['source'], 'default')
        self.assertEqual((await self.run_cli('server', '--reset', server=False))[1]['source'], 'default')
        self.assertFalse(path.exists())

    # ---- phones ----
    async def test_status_connect_disconnect_and_device_selection(self):
        self.phones.names[OTHER] = 'Blue'
        self.phones.connected = set()
        code, state = await self.run_cli('status')
        self.assertEqual((code, state['line']['state'], state['conversation']), (0, 'idle', None))
        self.assertEqual(state['devices'][1], {'address': OTHER, 'name': 'Blue', 'connected': False, 'ready': False, 'recovering': False})
        code, failure = await self.run_cli('connect')
        self.assertEqual((code, failure['error'], len(failure['devices'])), (1, 'device_required', 2))
        self.assertEqual((await self.run_cli('connect', '--device', 'nobody'))[1]['error'], 'device_not_found')
        code, result = await self.run_cli('connect', '--device', 'blue')
        self.assertEqual((code, result['device']['address'], result['device']['ready']), (0, OTHER, True))
        self.assertEqual((await self.run_cli('connect'))[1]['device']['address'], OTHER)   # The only connected phone.
        self.assertEqual(await self.run_cli('disconnect'), (0, {'ok': True, 'address': OTHER}))
        self.assertEqual(self.phones.connected, set())

    async def test_connect_reports_a_phone_that_is_not_ready(self):
        self.phones.connected, self.phones.ready = set(), False
        with patch.object(cli, 'CONNECT_SECONDS', .1):
            code, failure = await self.run_cli('connect', '--device', PHONE)
            self.assertEqual((code, failure['error'], failure['device']['connected']), (1, 'device_not_ready', True))
            self.phones.vanish = True
            self.assertEqual((await self.run_cli('connect', '--device', OTHER))[1], {'error': 'device_not_ready', 'device': None})

    async def test_scan_pair_and_remove(self):
        self.phones.unpaired, self.phones.connected = {OTHER}, set()
        self.phones.names[OTHER] = 'Blue'
        code, found = await self.run_cli('scan')
        self.assertEqual((code, found['devices'][1]), (0, {'address': OTHER, 'name': 'Blue', 'paired': False}))
        self.assertEqual((await self.run_cli('pair', 'Nobody'))[1]['error'], 'device_not_found')
        code, result = await self.run_cli('pair', 'blue')
        self.assertEqual((code, result['paired'], result['code'], result['device']['ready']), (0, True, '123456', True))
        self.assertEqual(self.phones.unpaired, set())
        self.assertEqual(await self.run_cli('remove', '--device', 'Blue'), (0, {'ok': True, 'address': OTHER}))
        self.assertEqual(await self.run_cli('remove', '--device', PHONE), (0, {'ok': True, 'address': PHONE}))   # Not connected.
        self.assertNotIn(OTHER, self.phones.current)

    async def test_pair_with_a_code_and_pairing_failures(self):
        self.phones.unpaired, self.phones.connected, self.phones.kind = {OTHER}, set(), 'passkey'
        self.phones.names.update({PHONE: 'Same', OTHER: 'Same'})
        self.assertEqual((await self.run_cli('pair', 'same'))[1]['error'], 'device_required')
        self.assertEqual(await self.run_cli('pair', OTHER.lower()), (1, {'error': 'pairing_code_required', 'kind': 'passkey'}))
        self.phones.ready = False
        with patch.object(cli, 'CONNECT_SECONDS', .1):
            code, result = await self.run_cli('pair', OTHER, '--code', '123456')
        self.assertEqual((code, result), (0, {'paired': True, 'address': OTHER, 'code': None, 'connected': False, 'error': 'device_not_ready'}))
        self.phones.unpaired, self.phones.kind, self.phones.fail = {OTHER}, 'confirmation', True
        self.assertEqual(await self.run_cli('pair', OTHER), (1, {'error': 'pairing_failed', 'pairingCode': '123456'}))
        self.phones.hang = True
        with patch.object(cli, 'PAIR_SECONDS', .1):
            self.assertEqual(await self.run_cli('pair', OTHER), (1, {'error': 'pairing_timeout'}))

    # ---- calls ----
    async def test_call_needs_a_context_and_reads_it_from_a_file_or_stdin(self):
        self.assertEqual(await self.run_cli('call', '+123', '--purpose', 'p', '--outcome', 'o', '--context', ' '),
                         (1, {'error': 'context_required'}))
        code, failure = await self.run_cli('call', '+123', '--purpose', 'p', '--outcome', 'o', '--context-file', str(self.root / 'missing'))
        self.assertEqual((code, failure['error']), (1, 'file_read_failed'))
        source = self.root / 'context.md'
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text('From a file.', encoding='utf-8')
        item = await self.call('--context-file', str(source), '--voice', 'marin')
        self.assertEqual((item['number'], item['direction']), ('+123', 'outbound'))
        task = self.runtime.store.load('tasks', self.runtime.items[item['id']]['taskId'])
        self.assertEqual((task['content'], task['voice'], task['purpose']), ('From a file.', 'marin', 'p'))
        self.assertEqual((await self.run_cli('status'))[1]['conversation']['id'], item['id'])
        self.assertEqual((await self.run_cli('hangup'))[1]['state'], 'ended')
        self.assertEqual(await self.run_cli('hangup'), (1, {'error': 'no_active_conversation'}))
        code, item = await self.run_cli('call', '+123', '--device', OTHER, '--purpose', 'p', '--outcome', 'o', '--context-file', '-', stdin='From stdin.')
        self.assertEqual(self.runtime.store.load('tasks', self.runtime.items[item['id']]['taskId'])['content'], 'From stdin.')

    async def test_listen_returns_complete_sentences_and_keeps_the_cursor(self):
        item = await self.call()
        key = item['id']
        with patch.object(cli, 'LONG_POLL_SECONDS', .03):     # More than one request in one wait.
            self.assertEqual((await self.run_cli('listen', '--timeout', '.1'))[1]['lines'], [])
        self.assertEqual(await self.run_cli('listen', '--timeout', '.1'),
                         (0, {'conversationId': key, 'state': 'active', 'ended': False, 'cursor': 0, 'lines': []}))
        self.speak(key, 1, 'Hello, ', 'ai')
        self.speak(key, 2, 'I am an AI. ', 'ai')
        code, first = await self.run_cli('listen', '--settle', '.05', '--conversation', key)
        self.assertEqual((first['cursor'], first['lines']), (2, [{'role': 'ai', 'text': 'Hello, I am an AI.'}]))
        # A second part arrives in the settle time. Then the text stops in the middle of a sentence.
        self.speak(key, 3, 'Press 1 ')
        asyncio.get_running_loop().call_later(.1, self.speak, key, 4, 'for English')
        code, second = await self.run_cli('listen', '--after', '2', '--settle', '.3')
        self.assertEqual((second['cursor'], second['lines'], second['partial']), (4, [{'role': 'caller', 'text': 'Press 1 for English'}], True))
        self.assertNotIn('partial', first)
        self.speak(key, 5, ' or say "agent." ')
        quoted = (await self.run_cli('listen', '--after', '4', '--settle', '.05'))[1]
        self.assertEqual((quoted['cursor'], 'partial' in quoted), (5, False))    # A closing quote does not hide the sentence end.
        self.speak(key, 6, 'Long speech')
        with patch.object(cli, 'MAX_TURN_SECONDS', 0):
            self.assertEqual((await self.run_cli('listen', '--after', '5'))[1]['lines'], [{'role': 'caller', 'text': 'Long speech'}])
        # A cursor that the live cache cannot serve uses the saved transcript.
        self.assertEqual((await self.run_cli('listen', '--after', '99', '--timeout', '.1'))[1]['lines'], [])
        self.assertEqual((await self.run_cli('listen', '--settle', '-1'))[0], 2)
        code, full = await self.run_cli('transcript')
        self.assertEqual((full['complete'], [line['role'] for line in full['lines']]), (False, ['ai', 'caller']))

    async def test_follow_prints_each_result_until_the_call_ends(self):
        item = await self.call()
        key = item['id']
        with patch.object(cli, 'LONG_POLL_SECONDS', .05):     # A quiet wait prints nothing.
            follow = asyncio.create_task(self.run_cli('listen', '--follow', '--settle', '.05', '--conversation', key))
            await asyncio.sleep(.2)
        self.speak(key, 1, 'Goodbye.')
        await asyncio.sleep(.4)
        self.assertEqual((await self.run_cli('hangup', '--conversation', key))[1]['endReason'], 'user_end')
        code, lines = await asyncio.wait_for(follow, 5)
        self.assertEqual(code, 0)
        self.assertEqual(lines[0]['lines'], [{'role': 'caller', 'text': 'Goodbye.'}])
        self.assertEqual((lines[-1]['ended'], lines[-1]['state'], lines[-1]['endReason'], lines[-1]['error']), (True, 'ended', 'user_end', None))
        code, after = await self.run_cli('listen', '--conversation', key, '--after', '0')
        self.assertEqual((after['ended'], after['lines']), (True, [{'role': 'caller', 'text': 'Goodbye.'}]))

    async def test_say_reports_the_receipt_and_keys_report_the_result(self):
        item = await self.call()
        process = self.phones.processes[PHONE]
        code, receipt = await self.run_cli('say', 'Ask for a refund.')
        self.assertEqual((code, receipt['status'], receipt['reason']), (0, 'injected', None))
        self.assertEqual((await self.run_cli('say', '--file', '-', '--no-wait', stdin='From stdin.'))[0], 0)
        self.assertEqual([c['content'] for c in process.commands], ['Ask for a refund.', 'From stdin.'])
        self.assertEqual((await self.run_cli('keys', '12#', '--gap', '500'))[1]['status'], 'submitted')
        self.assertEqual(self.phones.keys, ['1', '2', '#'])
        code, rejected = await self.run_cli('keys', '1x')
        self.assertEqual((code, rejected['status'], rejected['reason']), (1, 'rejected', 'invalid_arguments'))
        await self.run_cli('hangup')
        self.assertEqual(await self.run_cli('keys', '1', '--conversation', item['id']),
                         (1, {'error': 'conversation_not_active', 'status': 409}))

    async def test_say_stops_waiting_for_a_receipt_that_does_not_arrive(self):
        self.worker = Process    # Reports `written` only.
        await self.call()
        with patch.object(cli, 'RECEIPT_SECONDS', .15):
            code, receipt = await self.run_cli('say', 'Wait.')
        self.assertEqual((code, receipt['status']), (0, 'written'))

    async def test_interrupt_and_script_entry(self):
        with patch.object(cli, 'status', side_effect=KeyboardInterrupt):
            self.assertEqual(await self.run_cli('status'), (130, []))
        def entry():
            out = io.StringIO()
            with contextlib.redirect_stdout(out), patch.object(cli.sys, 'argv', ['ai-caller', '--server', self.url, 'status']):
                with self.assertRaises(SystemExit) as stop:
                    runpy.run_path(str(SCRIPT), run_name='__main__')
            return stop.exception.code, json.loads(out.getvalue())
        code, state = await asyncio.to_thread(entry)
        self.assertEqual((code, state['line']['state']), (0, 'idle'))
