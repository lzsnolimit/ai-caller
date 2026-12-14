import assert from 'node:assert/strict';
import { test } from 'node:test';
import { DelegatedKeypad, keypadArguments, keypadTool, type KeypadResult } from '../src/keypad.js';

const result: KeypadResult = {status:'submitted', reason:'commands_accepted', requested:4,
  submitted:4, attempted:4, unknown_index:null, ivr_received:'unverified'};
const envelope = (event: Record<string, unknown>, delegation_id='d1') => ({type:'response.event', delegation_id, event});
const created = (id='r1') => envelope({type:'response.created', response:{id}});
const completed = (id='r1') => envelope({type:'response.completed', response:{id,output:[]}});
const call = (call_id='c1', args='{"digits":"01*#","gap_ms":500}') => envelope({type:'response.output_item.done',
  item:{type:'function_call', call_id, name:'send_dtmf', arguments:args}});

test('nested complete items execute once and resume with the original call ID', async () => {
  const output: Record<string, any>[] = [], actions: unknown[] = [];
  const keypad = new DelegatedKeypad(event=>output.push(event), async (_id,args)=>{actions.push(args); return result;},
    ()=>assert.fail('unexpected failure'));
  keypad.observe(created());
  keypad.observe({type:'response.output_item.done', item:{type:'function_call'}});
  keypad.observe(envelope({type:'response.function_call_arguments.done', arguments:'{}'}));
  keypad.observe(call()); keypad.observe(call());
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(actions,[{digits:'01*#',gap_ms:500}]);
  assert.equal(output.length,0);
  keypad.observe(completed()); keypad.observe(completed());
  assert.equal(output.length,2);
  assert.equal(output[0]!.item.call_id,'c1');
  assert.equal(output[1]!.type,'response.create');
  assert(!JSON.stringify(output).includes('01*#'));
  keypad.observe(created('r2')); keypad.observe(call('c2')); keypad.observe(completed('r2'));
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(output.length,4);
  keypad.close();
});

test('schema rejects coercion and extra targets; invalid calls get a safe result', () => {
  assert.equal(keypadTool.name,'send_dtmf');
  assert.equal(keypadArguments.parse({digits:'0'}).gap_ms,500);
  for (const args of [{digits:1},{digits:'A'},{digits:'1',gap_ms:501},{digits:'1',url:'other'}])
    assert(!keypadArguments.safeParse(args).success);
  const output: Record<string, any>[] = [];
  const keypad = new DelegatedKeypad(event=>output.push(event), async()=>assert.fail('must not execute'),()=>assert.fail());
  keypad.observe(created()); keypad.observe(call('c1','{"digits":1}')); keypad.observe(completed());
  assert.equal(JSON.parse(output[0]!.item.output).reason,'invalid_arguments');
  keypad.close();
});

test('failed responses and close cancel actions and suppress late results', async () => {
  for (const end of ['response.failed','response.incomplete','response.cancelled','close']) {
    let signal: AbortSignal | undefined;
    let finish: ((value: KeypadResult)=>void) | undefined;
    const output: unknown[] = [];
    const keypad = new DelegatedKeypad(event=>output.push(event), (_id,_args,s)=>{
      signal=s; return new Promise(resolve=>{finish=resolve;});
    },()=>assert.fail());
    keypad.observe(created()); keypad.observe(call());
    if (end === 'close') keypad.close();
    else keypad.observe(envelope({type:end,response:{id:'r1'}}));
    assert(signal?.aborted);
    finish!(result); await new Promise(resolve=>setImmediate(resolve));
    assert.equal(output.length,0); keypad.close();
  }
});
