English | [简体中文](README.zh-CN.md)

# Command-line client (CLI)

`cli/ai_caller.py` controls a running gateway from a terminal, a script or an AI agent. It uses only the Python standard library (Python 3.9+) and the same HTTP API as the web console. Each command prints one JSON object.

```sh
python3 cli/ai_caller.py status
```

The default gateway address is `http://127.0.0.1:8765`. For a gateway on a different computer (for example a Raspberry Pi), save its address one time: `python3 cli/ai_caller.py server http://<address>:8765`. The address is saved in `~/.config/ai-caller/cli.json`. The priority is: `--server URL`, the `AI_CALLER_URL` variable, the saved address, the default. The CLI never uses a proxy. The API has no authentication; see [SECURITY.md](../SECURITY.md).

## Commands

| Command | Function |
| --- | --- |
| `server [URL] [--reset]` | Show the gateway address. With a URL: check that it answers, then save it for later commands. |
| `status` | The line, the paired phones and the current call. |
| `scan` | Find phones that show their Bluetooth settings page (about 10 seconds). |
| `pair ADDRESS_OR_NAME [--code C]` | Pair a new phone and connect it. Prints the pairing code. |
| `remove --device D` | Remove the pairing of a phone. |
| `connect [--device D]` | Connect a paired phone and wait until it can dial. |
| `disconnect [--device D]` | Disconnect a phone. |
| `call NUMBER --purpose P --outcome O (--context TEXT \| --context-file PATH)` | Connect the phone if necessary, save the task and dial. Prints the conversation `id`. |
| `listen [--after CURSOR] [--timeout S] [--settle S] [--follow]` | Wait for new conversation text. |
| `say TEXT` | Send a new instruction to the AI. Waits a short time for the receipt (`--no-wait` to skip). |
| `keys DIGITS [--gap 500\|1000]` | Press keypad keys (DTMF) on the call: 1 to 32 keys from `0-9`, `*`, `#`. |
| `transcript` | The saved conversation text. |
| `hangup` | End the call. |

- `--device` is a Bluetooth address or a phone name. Without it, the CLI uses the only connected phone, or the only paired phone.
- `--conversation ID` selects a conversation for `listen`, `say`, `keys`, `transcript` and `hangup`. Without it, the CLI uses the call that holds the line.
- `--context-file -` and `say --file -` read from standard input.
- `pair`: the phone must show its Bluetooth settings page. For a numeric comparison, the gateway side accepts automatically and the person with the phone accepts on the phone. The output shows the code only after the pairing ends: compare it with the code that the phone showed, and run `remove` if it is different or the phone showed no request. `--code` is only for a phone that asks for a passkey or a PIN.
- `scan` and `pair` return `line_busy` during a call.

Exit status: 0 success, 1 error, 2 usage error. An error prints `{"error":"<code>"}` with the gateway error code. `say` and `keys` also exit with 1 when their `status` is `rejected`, `partial`, `cancelled` or `unknown`.

## Listen

```sh
python3 cli/ai_caller.py listen --after 0 --timeout 30
```

```json
{"conversationId":"...","state":"active","ended":false,"cursor":12,
 "lines":[{"role":"caller","text":"Press 1 for English."}]}
```

`listen` returns when new text arrived and the speakers were quiet for `--settle` seconds (default 0.7), when the call ended, or at the timeout. Send `cursor` as `--after` in the next call. `--follow` does not exit: it prints one line for each result until the call ends.

The CLI uses a long poll (`GET /v1/conversations/{id}/transcript/wait`). The gateway answers when the text arrives, so the CLI adds only the settle time to the delay. When the text stops in the middle of a sentence, `listen` waits one more time (1.5 seconds) for the rest. Continuous speech is returned in parts of at most 8 seconds. A result with `"partial": true` ends in the middle of a sentence; the rest comes in the next result. The text itself is 1 to 2 seconds behind the audio.

## Agent skill

`skills/ai-caller/` is an agent skill that uses this CLI: connect the phone, dial with an initial context, follow the conversation, and send instructions and keypad keys. To install it for Claude Code, link the directory:

```sh
ln -s "$PWD/skills/ai-caller" ~/.claude/skills/ai-caller
```

The voice AI on the call always answers the other party by itself, in real time. The agent is a supervisor: its instructions arrive later than the speech. For a fast call, put all necessary facts in the initial context.
