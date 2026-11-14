import { randomBytes } from 'node:crypto';
import { z } from 'zod';

export const keypadArguments = z.object({
  digits: z.string().regex(/^[0-9*#]{1,32}$/),
  gap_ms: z.union([z.literal(500), z.literal(1000)]).default(500),
}).strict();
export type KeypadArguments = z.infer<typeof keypadArguments>;
export const keypadResult = z.object({
  status: z.enum(['submitted', 'partial', 'cancelled', 'unknown', 'rejected']),
  reason: z.enum(['commands_accepted', 'invalid_request', 'request_limit', 'invalid_arguments', 'busy',
    'not_active', 'call_changed', 'cancelled', 'deadline', 'platform_failed', 'transport_closed', 'transport_timeout']),
  requested: z.number().int().min(0).max(32), submitted: z.number().int().min(0).max(32),
  attempted: z.number().int().min(0).max(32), unknown_index: z.number().int().min(0).max(31).nullable(),
  ivr_received: z.literal('unverified'),
}).strict();
export type KeypadResult = z.infer<typeof keypadResult>;
export const keypadTool = {
  type: 'function', name: 'send_dtmf', strict: true,
  description: 'Send one keypad string for the current telephone input. Use the call context to choose digits. Do not join unknown menu steps. Results confirm platform commands only. Never repeat an unknown or partial action automatically.',
  parameters: {type: 'object', properties: {
    digits: {type: 'string', pattern: '^[0-9*#]{1,32}$'},
    gap_ms: {type: 'integer', enum: [500, 1000]},
  }, required: ['digits', 'gap_ms'], additionalProperties: false},
};
export const keypadInstructions = 'Delegate when the current telephone task needs keypad input. Only send_dtmf is available. Use this call conversation and prior tool results to choose the digits and timing. Do not read digits aloud or repeat them in tool results. A submitted command does not prove IVR receipt. Do not retry partial or unknown delivery automatically.';

type Batch = {id: string; delegation: string; complete: boolean; failed: boolean;
  calls: Map<string, {controller: AbortController; result?: KeypadResult}>};

/** Consume full nested items, then return all results once for the original response. */
export class DelegatedKeypad {
  private batches = new Map<string, Batch>();
  private seen = new Set<string>();
  private stopped = false;
  constructor(private readonly send: (event: Record<string, unknown>) => void,
    private readonly execute: (id: string, args: KeypadArguments, signal: AbortSignal) => Promise<KeypadResult>,
    private readonly fail: () => void) {}

  observe(envelope: Record<string, unknown>): void {
    if (this.stopped || envelope.type !== 'response.event') return;
    const event = envelope.event as Record<string, any> | undefined;
    const delegation = envelope.delegation_id;
    if (!event || typeof delegation !== 'string' || !delegation || delegation.length > 512) return;
    if (event.type === 'response.created') {
      const id = event.response?.id;
      if (typeof id !== 'string' || !id || id.length > 512 || this.batches.size >= 128) return this.fail();
      const prior = this.batches.get(delegation);
      if (prior && !prior.failed && prior.calls.size) return this.fail();
      this.batches.set(delegation, {id, delegation, complete: false, failed: false, calls: new Map()});
      return;
    }
    const batch = this.batches.get(delegation);
    if (!batch || batch.failed) return;
    if (['response.failed', 'response.incomplete', 'response.cancelled'].includes(event.type)) {
      if (event.response?.id !== batch.id) return;
      batch.failed = true;
      for (const call of batch.calls.values()) call.controller.abort();
      return;
    }
    if (event.type === 'response.completed') {
      if (event.response?.id !== batch.id) return;
      batch.complete = true;
      this.flush(batch);
      return;
    }
    if (event.type !== 'response.output_item.done' || event.item?.type !== 'function_call') return;
    const item = event.item;
    if (batch.complete || typeof item.call_id !== 'string' || !item.call_id || item.call_id.length > 512) return this.fail();
    if (this.seen.has(item.call_id)) return;
    if (this.seen.size >= 128) return this.fail();
    this.seen.add(item.call_id);
    const call: {controller: AbortController; result?: KeypadResult} = {controller: new AbortController()};
    batch.calls.set(item.call_id, call);
    let args: KeypadArguments;
    try {
      if (item.name !== 'send_dtmf' || typeof item.arguments !== 'string' || item.arguments.length > 1024) throw Error();
      args = keypadArguments.parse(JSON.parse(item.arguments));
    } catch {
      call.result = {status:'rejected', reason:'invalid_arguments', requested:0, submitted:0, attempted:0, unknown_index:null, ivr_received:'unverified'};
      this.flush(batch);
      return;
    }
    void this.execute(randomBytes(16).toString('hex'), args, call.controller.signal).then(result => {
      call.result = keypadResult.parse(result);
      this.flush(batch);
    }).catch(() => { if (!this.stopped) this.fail(); });
  }

  private flush(batch: Batch): void {
    if (this.stopped || batch.failed || !batch.complete || !batch.calls.size
      || [...batch.calls.values()].some(call => !call.result)) return;
    try {
      for (const [call_id, call] of batch.calls) this.send({type:'response.item.create', item:{
        type:'function_call_output', call_id, output:JSON.stringify(call.result)}});
      batch.calls.clear();
      this.send({type:'response.create'});
    } catch { this.fail(); }
  }

  close(): void {
    this.stopped = true;
    for (const batch of this.batches.values()) for (const call of batch.calls.values()) call.controller.abort();
    this.batches.clear();
  }
}
