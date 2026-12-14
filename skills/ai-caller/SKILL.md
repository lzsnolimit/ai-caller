---
name: ai-caller
description: Make a real phone call through the local AI Caller gateway and supervise it. A realtime voice AI speaks on the call; you supply the number and the initial context, read the live conversation, send new instructions and press keypad keys. Use when the user asks you to call a number, phone a business, navigate a phone menu (IVR) or get information by phone.
---

# AI Caller

You are the supervisor of a phone call. A realtime voice AI speaks on the call and answers the other party immediately. You do not speak. You give the voice AI its task, read the conversation, and send instructions or keypad keys when the call needs them.

The gateway runs on this computer or on a different one (for example a Raspberry Pi). `$CLI server` shows the address in use and if it answers. To use a gateway on a different computer, save its address one time: `$CLI server http://<address>:8765`. Do not start a gateway yourself: on a Mac, the gateway turns off system Bluetooth. If a command returns `gateway_unreachable`, tell the user.

## Command

`ai-caller` is in the same directory as this file. Each command prints one JSON object. Exit status 0 is success. On an error, the output is `{"error":"<code>"}`.

```sh
CLI=<directory of this SKILL.md>/ai-caller
```


## Procedure

### 1. Connect the phone

```sh
$CLI status              # line state, paired phones, current call
$CLI connect             # the only paired phone; or: --device <address or name>
```

- Dial only when `line.state` is `idle`.
- `call` connects the phone automatically. Use `connect` only to check the phone first.
- To add a new phone, the user must open the Bluetooth settings page on the phone and keep it open. Then:

  ```sh
  $CLI scan                      # phones that can be found now, about 10 seconds
  $CLI pair "<name or address>"  # pairs, then connects; prints the pairing code
  ```

  The gateway side accepts the pairing code automatically, and the user accepts on the phone. The output shows the `code` only after the pairing ends. Then tell the user this code and ask if the phone showed the same code. If the code was different, or the phone showed no pairing request, remove the pairing at once (`$CLI remove --device <name>`) and tell the user. Use `--code` only when the phone asks for a passkey or a PIN.
- `scan` and `pair` are not possible during a call (`line_busy`).
- Remove a pairing (`$CLI remove --device <name>`) only when the user asks for it.

### 2. Dial with the initial context

```sh
$CLI call 5551234567 \
  --purpose "Book a table" \
  --outcome "A confirmed booking: date, time, number of people" \
  --context-file /path/to/context.md      # or --context "text"
```

The output contains the conversation `id`. Keep it and use `--conversation <id>` in all later commands.

Before you dial, get from the user all the data that the other party will ask for to identify the account or the person (for example a member number, a name, a date of birth, an address). A human agent asks for it in the first seconds. If the user does not give it, tell the user that the call can stop at the identity check, then dial only if the user agrees.

The voice AI knows only what you write in the context. Write the full context before you dial:

- Who the AI speaks for, and what it must say and ask.
- All the facts that the other party can ask for (names, dates, order numbers, limits).
- What the AI must not disclose or agree to.
- Recorded messages and menus: tell the AI to stay silent while a recording plays, and to speak only when the system asks a question or a person answers.
- What to do when it does not know an answer: say "one moment, please" and wait for an instruction. Do not guess.
- When the task is complete: say goodbye. The AI cannot hang up. You hang up.

A complete context is the most important speed factor. The voice AI answers in real time from the context. Your instructions arrive some seconds later.

### 3. Listen and control

Start one background listener for the full call. It prints one JSON line each time a speaker stops, and exits when the call ends:

```sh
$CLI listen --follow --conversation <id>
```

Run it as a background task that sends you each output line (for example, the Monitor tool). If you cannot use a background task, use single waits in a loop:

```sh
$CLI listen --conversation <id> --after <cursor> --timeout 30
```

Each result is:

```json
{"conversationId":"...","state":"active","ended":false,"cursor":12,
 "lines":[{"role":"caller","text":"Press 1 for English."}]}
```

- `role` `caller` is the other party. `ai` is the voice AI.
- Send the `cursor` of the last result as `--after` in the next single wait. The first wait uses `--after 0`.
- `ended: true` means that the call ended. `endReason` and `error` give the cause.
- An empty `lines` list with `ended: false` is a timeout. Wait again.
- `partial: true` means that the last sentence is not complete (slow or long speech). The rest comes in the next result. For a menu or a question, wait for the rest before you act.
- State `dialing` or `starting` means that the other party did not answer yet.

Controls during the call:

```sh
$CLI say "The order number is A123. Ask for a refund." --conversation <id>
$CLI keys 1 --conversation <id>            # keypad keys: 0-9 * #, 1 to 32 keys
$CLI keys "12345#" --gap 1000 --conversation <id>
$CLI hangup --conversation <id>
```

- `say` gives the voice AI a new instruction. Status `injected` means that the AI received it. It does not prove that the AI said it. Read the next lines to confirm.
- `keys` presses the keys directly on the call. Status `submitted` means that the phone accepted the keys. It does not prove that the menu received them. Read the next lines to confirm. Do not send the same keys again after `unknown` or `partial` before you confirm what the menu did.
- When `say` or `keys` does not succeed, the output is the result object with its `status` and `reason` (not `{"error":...}`), and the exit status is 1.
- The voice AI can also press keys by itself when the context tells it to. To prevent double input, select one method in the context: tell the AI "do not press keys; the operator presses them", or let the AI do all key input.

### 4. End

When the result is reached, or the other party said goodbye, run `hangup`. Then read the full text if necessary:

```sh
$CLI transcript --conversation <id>
```

Report the result to the user from the transcript. Do not claim a result that the transcript does not show.

## Speed rules

The other party is waiting on a live call. Slow supervision makes the call fail.

- Do not wait for a perfect picture. Act on each result immediately.
- Keep each instruction short: one or two sentences with the exact fact or action.
- Do no other work (file reads, searches, long analysis) while the call is active. Prepare all facts before you dial.
- For a menu prompt ("press 1 for ..."), send `keys` at once. Do not send a `say` first.
- Send nothing when the conversation goes well. The voice AI does not need an approval for each sentence.
- The text is 1 to 2 seconds behind the audio. A result can be older than the call state.

## Errors

| Code | Meaning | Action |
| --- | --- | --- |
| `gateway_unreachable` | The gateway does not run. | Tell the user to start it. |
| `device_required` | More than one phone is paired. | Use `--device`. The output lists the phones. |
| `device_not_found`, `device_not_ready` | The phone is not paired, not found by the scan, or did not connect. | Tell the user to check the phone and its Bluetooth settings page. |
| `pairing_failed`, `pairing_expired`, `pairing_timeout` | The pairing did not complete. | Ask the user to remove the gateway from the phone's Bluetooth list, then try `pair` again. |
| `ai_model_unavailable` | The voice model cannot start. The gateway did not dial. | Do not dial again. Tell the user to check the model key and settings on the gateway. |
| `ai_audio_failed` (in a `listen` result) | The voice AI could not start or lost the model. The gateway hangs up. | Do not dial again. Tell the user to check the model key and settings on the gateway. |
| `line_busy`, `phone_busy` | A call is in progress. | Do not dial. Check `status`. |
| `line_recovering`, `device_recovering` | The last call is not fully cleaned up. | Wait, then check `status`. Tell the user if it stays. |
| `conversation_not_active` | The call ended, or the AI is not ready yet. | Check the state with `listen`. |
| `no_active_conversation` | No call holds the line. | Use `--conversation <id>`. |

## Safety

- Call only numbers that the user gave you or approved. Do not call emergency numbers.
- Put in the context only the personal data that the task needs.
- A call uses the user's real phone number and SIM. Each call can cost money.
