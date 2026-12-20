# Changelog

All notable changes to this project are recorded in this file. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Changed

- The license is now the MIT + NO CLAUDE License (MITNC-1.0). Earlier versions stay under the MIT License; that notice is kept in `LICENSES/MIT.txt`.

### Fixed

- An inbound call is answered only when the realtime voice model can start a test session. If not, the phone continues to ring.
- A scan or a new pairing during a call returns 409 `line_busy`.
- An outbound call starts a test session with the realtime voice model before the dial. When the model cannot start, the dial returns 503 `ai_model_unavailable` and no call is placed.
- Linux: a call that the other party ended is no longer recorded as `failed` with `phone_hangup_failed`. A call object that is gone is not treated as an unsupported hang-up.
- Linux: the phone scan uses classic Bluetooth only and runs for 10 seconds, so the list shows phones with their names and not nearby low-energy devices.
- Linux: the pairing agent is the default agent, and a paired phone is set to trusted. Before, a confirmation from the phone side had no agent, and the phone's hands-free connection was rejected after pairing.
- Linux: keypad keys use the phone-level `SendTones` when the call object has no such method.

### Added

- CLI: `server` saves the gateway address (for a gateway on a different computer), and `scan`, `pair` and `remove` manage phones without the web console.
- Command-line client `cli/ai_caller.py` and the agent skill `skills/ai-caller/`: an AI agent on the same computer can connect a phone, dial with an initial context, follow the conversation, send instructions and press keypad keys. New endpoints: `POST /v1/conversations/{id}/keypad` (operator keypad keys) and `GET /v1/conversations/{id}/transcript/wait` (long poll for new transcript text).
- Optional call recording. Set `PHONE_RECORD_CALLS=1` to save a private stereo WAV at `conversations/<id>/call.wav` (left: phone, right: AI). Off by default. A recording failure does not affect the call. After the call ends, the console can play the file.
- Bluetooth hands-free (HFP) gateway for a real phone, on a Mac (built-in controller) or on Linux / Raspberry Pi (BlueZ + PipeWire).
- AI voice agent for outbound calls, with a saved task per call and live operator instructions.
- Automatic answer of incoming calls after about 3 seconds, with a per-phone inbound prompt and a fixed guard prompt.
- Saved conversations (outbound and inbound) with full transcripts. Each record keeps the dialed number, or the caller number when the phone provides a numeric caller ID. The console shows that number. Logs, transcripts and the device call list still omit phone numbers. Call audio is not stored.
- Web console in English and Chinese: devices, pairing, calls, live transcript, listen-in and voice selection.
- One call line with recoverable per-call lifecycle.
