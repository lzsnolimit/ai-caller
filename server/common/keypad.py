"""Call-owned DTMF sequences. Results describe native commands, not IVR receipt."""
import asyncio
import re


class Keypad:
    DEADLINE_SECONDS = 45
    MAX_REQUESTS = 128

    def __init__(self, session):
        self.session = session
        self.results = {}
        self.cancelled = set()
        self.active = None
        self.stopped = False

    @staticmethod
    def result(status, reason, requested=0, submitted=0, attempted=0):
        return dict(status=status, reason=reason, requested=requested, submitted=submitted,
                    attempted=attempted, unknown_index=submitted if attempted > submitted else None,
                    ivr_received='unverified')

    def allowed(self):
        s = self.session
        return (not self.stopped and not s.finishing and s.runtime.line.session is s
                and s.accepting() and s.process is not None and s.process.returncode is None
                and s.tracker is not None and s.tracker.state == 'active')

    async def submit(self, request_id, args):
        if not isinstance(request_id, str) or not re.fullmatch(r'[a-f0-9]{32}', request_id):
            return self.result('rejected', 'invalid_request')
        if request_id in self.results:
            return await asyncio.shield(self.results[request_id])
        cancelled = request_id in self.cancelled
        if not cancelled and len(self.results) + len(self.cancelled) >= self.MAX_REQUESTS:
            return self.result('rejected', 'request_limit')
        self.cancelled.discard(request_id)
        future = asyncio.get_running_loop().create_future()
        self.results[request_id] = future
        valid = (isinstance(args, dict) and set(args) <= {'digits', 'gap_ms'}
                 and isinstance(args.get('digits'), str)
                 and re.fullmatch(r'[0-9*#]{1,32}', args['digits'])
                 and type(args.get('gap_ms', 500)) is int and args.get('gap_ms', 500) in (500, 1000))
        if not valid:
            future.set_result(self.result('rejected', 'invalid_arguments'))
        elif cancelled:
            future.set_result(self.result('cancelled', 'cancelled', len(args['digits'])))
        elif self.active is not None:
            future.set_result(self.result('rejected', 'busy', len(args['digits'])))
        elif not self.allowed():
            future.set_result(self.result('rejected', 'not_active', len(args['digits'])))
        else:
            task = asyncio.create_task(self.run(args['digits'], args.get('gap_ms', 500), future))
            self.active = (request_id, task)
            def finished(_):
                # Cancellation can arrive before the coroutine starts.
                if not future.done():
                    future.set_result(self.result('cancelled', 'cancelled', len(args['digits'])))
                if self.active and self.active[1] is task:
                    self.active = None
            task.add_done_callback(finished)
        return await asyncio.shield(future)

    async def run(self, digits, gap_ms, future):
        submitted = attempted = 0
        status, reason = 'submitted', 'commands_accepted'
        s = self.session
        call_id, identity = s.item.get('callId'), s.item.get('identity')
        deadline = asyncio.get_running_loop().time() + self.DEADLINE_SECONDS

        def guard():
            nonlocal attempted
            valid = (self.allowed() and s.item.get('callId') == call_id
                     and s.item.get('identity') == identity
                     and asyncio.get_running_loop().time() < deadline)
            if valid:
                attempted += 1
            return valid

        try:
            async with asyncio.timeout_at(deadline):
                for index, digit in enumerate(digits):
                    if index:
                        await asyncio.sleep(gap_ms / 1000)
                    if not self.allowed():
                        status, reason = 'cancelled', 'not_active'
                        break
                    if not identity or await s.adapter.call_snapshot(s.address, call_id, identity) != 'active':
                        status, reason = 'cancelled', 'call_changed'
                        break
                    if not await s.adapter.send_dtmf_owned(s.address, call_id, identity, digit, guard):
                        status, reason = 'cancelled', 'call_changed'
                        break
                    submitted += 1
        except asyncio.CancelledError:
            status, reason = 'cancelled', 'cancelled'
        except TimeoutError:
            status, reason = 'partial' if submitted else 'rejected', 'deadline'
        except Exception:
            status, reason = 'partial' if submitted else 'rejected', 'platform_failed'
        finally:
            if attempted > submitted:
                status = 'unknown'
            future.set_result(self.result(status, reason, len(digits), submitted, attempted))
            self.active = None

    def cancel(self, request_id=None):
        if request_id is None:
            self.stopped = True
        elif (isinstance(request_id, str) and re.fullmatch(r'[a-f0-9]{32}', request_id)
              and request_id not in self.results
              and len(self.results) + len(self.cancelled) < self.MAX_REQUESTS):
            # A buffered cancel can arrive before the request coroutine starts.
            # Keep its ID until submit replaces it with a terminal result.
            # At capacity, submit rejects all unknown IDs without sending keys.
            self.cancelled.add(request_id)
        if self.active and (request_id is None or self.active[0] == request_id):
            self.active[1].cancel()

    async def close(self):
        task = self.active[1] if self.active else None
        self.cancel()
        if task:
            await asyncio.gather(task, return_exceptions=True)
