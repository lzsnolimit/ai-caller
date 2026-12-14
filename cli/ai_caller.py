#!/usr/bin/env python3
"""Command-line client for the AI Caller gateway, for agents and scripts.

Standard library only. Each command prints one JSON object and exits.
Exit status: 0 success, 1 gateway or call error, 2 usage error.
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_URL = 'http://127.0.0.1:8765'
LIVE = ('dialing', 'answering', 'starting', 'active', 'ending')
POLL_SECONDS = 0.5
RECEIPT_POLL_SECONDS = 0.15
SETTLE_SECONDS = 0.7     # Text is quiet for this long before `listen` returns it.
SENTENCE_SECONDS = 1.5   # Extra wait when the text stops in the middle of a sentence.
MAX_TURN_SECONDS = 8     # `listen` returns continuous speech in parts of this length.
CONNECT_SECONDS = 30
RECEIPT_SECONDS = 6
LONG_POLL_SECONDS = 25   # One request to the gateway waits this long at most.
PAIR_SECONDS = 90
SENTENCE_END = ('.', '?', '!', '。', '？', '！')
CLOSERS = '"\'”’)]）】」』'      # Ignored after the last punctuation mark.
ADDRESS = re.compile(r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}')


def config_path():
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'ai-caller' / 'cli.json'


def saved_server():
    try:
        value = json.loads(config_path().read_text(encoding='utf-8')).get('server')
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) and value else None


def resolve_server(option):
    """The address and where it comes from: option, environment, saved file, then the default."""
    for source, value in (('option', option), ('environment', os.environ.get('AI_CALLER_URL')), ('saved', saved_server())):
        if value:
            return value.rstrip('/'), source
    return DEFAULT_URL, 'default'


class Failure(Exception):
    def __init__(self, code, **detail):
        self.code, self.detail = code, detail
        super().__init__(code)


class Gateway:
    def __init__(self, base):
        self.base = base.rstrip('/')
        # The gateway is local or on a trusted LAN. Never send it through a proxy.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, method, path, body=None, timeout=30):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data=data, method=method,
                                         headers={'Content-Type': 'application/json'})
        try:
            with self.opener.open(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            try:
                code = json.load(error)['error']['code']
            except Exception:
                code = f'http_{error.code}'
            raise Failure(code, status=error.code) from None
        except (OSError, ValueError):
            raise Failure('gateway_unreachable', url=self.base) from None

    def console(self):
        return self.request('GET', '/v1/console')


def device_view(device):
    return {'address': device['address'], 'name': device.get('name'), 'connected': bool(device.get('connected')),
            'ready': bool(device.get('connected') and device.get('hfp')), 'recovering': bool(device.get('recovering'))}


def select_device(devices, wanted):
    """An address or a name. With no value: the only connected phone, or the only paired phone."""
    paired = [d for d in devices if d.get('paired')]
    if wanted:
        found = [d for d in paired if wanted.lower() in (d['address'].lower(), (d.get('name') or '').lower())]
    else:
        connected = [d for d in paired if d.get('connected')]
        found = connected if len(connected) == 1 else paired
    if len(found) != 1:
        raise Failure('device_not_found' if not found else 'device_required',
                      devices=[device_view(d) for d in paired])
    return found[0]


def ensure_connected(gateway, wanted):
    device = select_device(gateway.console()['devices'], wanted)
    selected = device['address']
    if not device.get('connected'):
        gateway.request('POST', f'/v1/management/{urllib.parse.quote(selected)}/connect', timeout=CONNECT_SECONDS + 15)
    deadline = time.monotonic() + CONNECT_SECONDS
    while True:
        device = next((d for d in gateway.console()['devices'] if d['address'] == selected), None)
        if device and device.get('connected') and device.get('hfp'):
            return device
        if time.monotonic() >= deadline:
            raise Failure('device_not_ready', device=device_view(device) if device else None)
        time.sleep(POLL_SECONDS)


def conversation_id(gateway, key):
    """The given ID, or the conversation that holds the line."""
    key = key or gateway.console()['line'].get('conversationId')
    if not key:
        raise Failure('no_active_conversation')
    return urllib.parse.quote(key, safe='')


def conversation_view(item):
    fields = ('id', 'direction', 'address', 'number', 'state', 'ai', 'error', 'endReason', 'answeredAt', 'endedAt')
    return {k: item.get(k) for k in fields}


def read_text(value, path):
    if path:
        if path == '-':
            return sys.stdin.read()
        with open(path, encoding='utf-8') as source:
            return source.read()
    return value


def merge(events):
    """Join the fragments of one speaker into one line."""
    lines = []
    for event in events:
        if lines and lines[-1]['role'] == event['role']:
            lines[-1]['text'] += event['text']
        else:
            lines.append({'role': event['role'], 'text': event['text']})
    for line in lines:
        line['text'] = line['text'].strip()
    return [line for line in lines if line['text']]


def server(gateway, args):
    """Show, save or reset the gateway address that this computer uses."""
    path = config_path()
    if args.reset:
        path.unlink(missing_ok=True)
    elif args.url:
        parts = urllib.parse.urlsplit(args.url)
        if parts.scheme not in ('http', 'https') or not parts.hostname or parts.path.strip('/') or parts.query:
            raise Failure('invalid_server_url')
        target = Gateway(args.url)
        target.console()    # Save only an address that answers as a gateway.
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(json.dumps({'server': target.base}) + '\n', encoding='utf-8')
    url, source = resolve_server(None if args.url or args.reset else args.server)
    try:
        Gateway(url).console()
        reachable = True
    except Failure:
        reachable = False
    return {'server': url, 'source': source, 'reachable': reachable, 'file': str(path)}


def status(gateway, args):
    snapshot = gateway.console()
    active = snapshot['line'].get('conversationId')
    return {'line': snapshot['line'],
            'devices': [device_view(d) for d in snapshot['devices'] if d.get('paired')],
            'conversation': next((conversation_view(c) for c in snapshot['conversations'] if c['id'] == active), None)}


def connect(gateway, args):
    return {'device': device_view(ensure_connected(gateway, args.device))}


def disconnect(gateway, args):
    device = select_device(gateway.console()['devices'], args.device)
    gateway.request('POST', f"/v1/management/{urllib.parse.quote(device['address'])}/disconnect")
    return {'ok': True, 'address': device['address']}


def scan(gateway, args):
    found = gateway.request('POST', '/v1/discovery', timeout=60)['devices']
    return {'devices': [{'address': d['address'], 'name': d.get('name'), 'paired': bool(d.get('paired'))} for d in found]}


def pair(gateway, args):
    """Pair a phone that shows its Bluetooth settings page, then connect it."""
    selected = args.device.upper()
    if not ADDRESS.fullmatch(selected):
        found = [d for d in scan(gateway, args)['devices'] if (d['name'] or '').lower() == args.device.lower()]
        if len(found) != 1:
            raise Failure('device_not_found' if not found else 'device_required', devices=found)
        selected = found[0]['address']
    session = gateway.request('POST', '/v1/pairings', {'address': selected})
    path, code, answered = f"/v1/pairings/{session['id']}", None, False
    deadline = time.monotonic() + PAIR_SECONDS
    while session['state'] in ('connecting', 'waiting'):
        if session['state'] == 'connecting':
            answered = False
        elif not answered:
            kind = session.get('kind')
            if kind == 'confirmation':
                # The gateway accepts. The person with the phone compares the code and accepts there.
                code, reply = session.get('code'), {'address': selected, 'accept': True}
            elif args.code:
                reply = {'address': selected, 'code': args.code}
            else:
                gateway.request('DELETE', path)
                raise Failure('pairing_code_required', kind=kind)
            gateway.request('POST', path, reply)
            answered = True
        if time.monotonic() >= deadline:
            gateway.request('DELETE', path)
            raise Failure('pairing_timeout')
        time.sleep(0.3)
        session = gateway.request('GET', path)
    if session['state'] != 'paired':
        raise Failure(session.get('error') or 'pairing_' + session['state'], pairingCode=code)
    try:
        device = device_view(ensure_connected(gateway, selected))
    except Failure as failure:
        return {'paired': True, 'address': selected, 'code': code, 'connected': False, 'error': failure.code}
    return {'paired': True, 'code': code, 'device': device}


def remove(gateway, args):
    device = select_device(gateway.console()['devices'], args.device)
    if device.get('connected'):
        gateway.request('POST', f"/v1/management/{urllib.parse.quote(device['address'])}/disconnect")
    gateway.request('POST', f"/v1/management/{urllib.parse.quote(device['address'])}/remove")
    return {'ok': True, 'address': device['address']}


def call(gateway, args):
    content = read_text(args.context, args.context_file)
    if not content or not content.strip():
        raise Failure('context_required')
    device = ensure_connected(gateway, args.device)
    body = {'address': device['address'], 'number': args.number,
            'task': {'purpose': args.purpose, 'outcome': args.outcome, 'content': content, 'source': 'editor'}}
    if args.voice:
        body['voice'] = args.voice
    return conversation_view(gateway.request('POST', '/v1/conversations', body, timeout=90))


def wait(gateway, key, after, seconds):
    """Long poll. The gateway answers at once when text arrives or the call ends."""
    update = gateway.request('GET', f'/v1/conversations/{key}/transcript/wait?after={after}&timeout={seconds:.2f}',
                             timeout=seconds + 15)
    if update['gap'] or not update['live']:
        # The live cache does not hold everything. The saved transcript does.
        record = gateway.request('GET', f'/v1/conversations/{key}/transcript')
        update.update(state=record['state'], live=record['state'] in LIVE,
                      events=[e for e in record['events'] if e['seq'] > after])
    return update


def complete(events):
    return events[-1]['text'].rstrip().rstrip(CLOSERS).endswith(SENTENCE_END)


def turn(gateway, key, after, timeout, settle):
    """New text after the cursor, returned when the speakers are quiet for `settle` seconds."""
    started = time.monotonic()
    events, first, extended = [], None, False
    while True:
        now = time.monotonic()
        if events:
            seconds = min(SENTENCE_SECONDS if extended else settle, max(0.0, first + MAX_TURN_SECONDS - now))
        else:
            seconds = min(max(0.0, started + timeout - now), LONG_POLL_SECONDS)
        update = wait(gateway, key, events[-1]['seq'] if events else after, seconds)
        if update['events'] and first is None:
            first = time.monotonic()
        events += update['events']
        if not update['live']:
            break
        if events:
            if time.monotonic() - first >= MAX_TURN_SECONDS:
                break
            if update['events']:
                extended = False
            elif extended or complete(events):
                break
            else:
                extended = True     # Slow speech: the sentence is not complete. Wait one more time.
        elif time.monotonic() - started >= timeout:
            break
    result = {'conversationId': update['conversationId'], 'state': update['state'], 'ended': not update['live'],
              'cursor': events[-1]['seq'] if events else after, 'lines': merge(events)}
    if events and update['live'] and not complete(events):
        result['partial'] = True    # More text of this sentence can follow.
    if result['ended']:
        item = gateway.request('GET', f'/v1/conversations/{key}')
        result.update(endReason=item.get('endReason'), error=item.get('error'))
    return result


def listen(gateway, args):
    key = conversation_id(gateway, args.conversation)
    if not args.follow:
        return turn(gateway, key, args.after, args.timeout, args.settle)
    after = args.after
    while True:
        result = turn(gateway, key, after, LONG_POLL_SECONDS, args.settle)
        after = result['cursor']
        if result['lines'] or result['ended']:
            print(json.dumps(result, ensure_ascii=False), flush=True)
        if result['ended']:
            return None


def say(gateway, args):
    key = conversation_id(gateway, args.conversation)
    content = read_text(args.text, args.file)
    command = gateway.request('POST', f'/v1/conversations/{key}/commands', {'content': content})
    deadline = time.monotonic() + RECEIPT_SECONDS
    while not args.no_wait and command['status'] in ('accepted', 'written') and time.monotonic() < deadline:
        time.sleep(RECEIPT_POLL_SECONDS)
        commands = gateway.request('GET', f'/v1/conversations/{key}').get('commands', [])
        command = next((c for c in commands if c['id'] == command['id']), command)
    return {'id': command['id'], 'status': command['status'], 'reason': command.get('reason')}


def keys(gateway, args):
    key = conversation_id(gateway, args.conversation)
    return gateway.request('POST', f'/v1/conversations/{key}/keypad',
                           {'digits': args.digits, 'gap_ms': args.gap}, timeout=60)


def transcript(gateway, args):
    key = conversation_id(gateway, args.conversation)
    record = gateway.request('GET', f'/v1/conversations/{key}/transcript')
    return {'conversationId': record['conversationId'], 'state': record['state'],
            'complete': record['complete'], 'lines': merge(record['events'])}


def hangup(gateway, args):
    key = conversation_id(gateway, args.conversation)
    return conversation_view(gateway.request('POST', f'/v1/conversations/{key}/end', timeout=60))


def seconds(value):
    number = float(value)
    if not 0 <= number <= 3600:
        raise argparse.ArgumentTypeError('must be from 0 to 3600')
    return number


def parser():
    root = argparse.ArgumentParser(prog='ai-caller', description='Control the AI Caller gateway. Output is JSON.')
    root.add_argument('--server', metavar='URL',
                      help=f'gateway address for this command (default: AI_CALLER_URL, the saved address, or {DEFAULT_URL})')
    commands = root.add_subparsers(dest='command', required=True)

    def add(name, handler, text):
        command = commands.add_parser(name, help=text, description=text)
        command.set_defaults(handler=handler)
        return command

    def conversation(command):
        command.add_argument('--conversation', metavar='ID', help='default: the call that holds the line')

    def device(command):
        command.add_argument('--device', metavar='ADDRESS_OR_NAME', help='default: the only connected or paired phone')

    command = add('server', server, 'Show the gateway address. With a URL: check it and save it for later commands.')
    target = command.add_mutually_exclusive_group()
    target.add_argument('url', nargs='?', metavar='URL', help='for example http://192.168.1.20:8765')
    target.add_argument('--reset', action='store_true', help='remove the saved address')
    add('status', status, 'Show the line, the paired phones and the current call.')
    device(add('connect', connect, 'Connect a paired phone and wait until it can dial.'))
    device(add('disconnect', disconnect, 'Disconnect a phone.'))
    add('scan', scan, 'Find phones that show their Bluetooth settings page. Takes about 10 seconds.')
    command = add('pair', pair, 'Pair a new phone and connect it. The person with the phone accepts the code on the phone.')
    command.add_argument('device', metavar='ADDRESS_OR_NAME', help='from the scan result')
    command.add_argument('--code', help='only when the phone asks for a passkey or a PIN')
    command = add('remove', remove, 'Remove the pairing of a phone.')
    command.add_argument('--device', metavar='ADDRESS_OR_NAME', required=True)

    command = add('call', call, 'Dial a number with a task for the AI. Connects the phone if necessary.')
    command.add_argument('number', help='digits, with an optional + prefix')
    command.add_argument('--purpose', required=True, help='why the AI makes this call')
    command.add_argument('--outcome', required=True, help='the result that you want')
    source = command.add_mutually_exclusive_group(required=True)
    source.add_argument('--context', help='initial context: full instructions for the AI')
    source.add_argument('--context-file', metavar='PATH', help='read the context from a file (- is stdin)')
    command.add_argument('--voice', help='AI voice name')
    device(command)

    command = add('listen', listen, 'Wait for new conversation text. Returns on new text, call end or timeout.')
    command.add_argument('--after', type=int, default=0, metavar='CURSOR', help='the cursor of the last result (default 0)')
    command.add_argument('--timeout', type=seconds, default=30, metavar='SECONDS', help='maximum wait (default 30)')
    command.add_argument('--settle', type=seconds, default=SETTLE_SECONDS, metavar='SECONDS',
                         help=f'quiet time that ends one result (default {SETTLE_SECONDS})')
    command.add_argument('--follow', action='store_true',
                         help='do not exit: print one JSON line for each result until the call ends')
    conversation(command)

    command = add('say', say, 'Send a new instruction to the AI during the call.')
    source = command.add_mutually_exclusive_group(required=True)
    source.add_argument('text', nargs='?', help='the instruction')
    source.add_argument('--file', metavar='PATH', help='read the instruction from a file (- is stdin)')
    command.add_argument('--no-wait', action='store_true', help='do not wait for the receipt from the AI')
    conversation(command)

    command = add('keys', keys, 'Press keypad keys (DTMF) on the call.')
    command.add_argument('digits', help='1 to 32 keys from 0-9, * and #')
    command.add_argument('--gap', type=int, choices=(500, 1000), default=500, help='milliseconds between keys')
    conversation(command)

    conversation(add('transcript', transcript, 'Show the saved conversation text.'))
    conversation(add('hangup', hangup, 'End the call.'))
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = args.handler(Gateway(resolve_server(args.server)[0]), args)
    except Failure as failure:
        print(json.dumps({'error': failure.code, **failure.detail}, ensure_ascii=False))
        return 1
    except OSError as error:
        print(json.dumps({'error': 'file_read_failed', 'detail': error.strerror}, ensure_ascii=False))
        return 1
    except KeyboardInterrupt:
        return 130
    if result is None:
        return 0
    print(json.dumps(result, ensure_ascii=False))
    # `say` and `keys` report a result that is not a success in `status`.
    return 1 if result.get('status') in ('rejected', 'partial', 'cancelled', 'unknown') else 0


if __name__ == '__main__':
    raise SystemExit(main())
