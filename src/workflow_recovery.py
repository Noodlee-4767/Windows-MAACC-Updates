"""Bounded, per-tab initialization verification; no answering logic."""
_RECOVERY_TASK_OWNER = contextvars.ContextVar('recovery_task_owner', default=None)


class WorkflowRecovery:
    LIMIT = 420.0
    CLOSE_FRIEND = '#secondary_user_popup:visible .addFriendContainer:visible #closePopup:visible'

    def __init__(self, automation, clock=time.monotonic):
        self.automation, self.clock = automation, clock
        self.records = weakref.WeakKeyDictionary()
        self.deadline = None
        self.expired = False
        self.phase_complete = False

    def new_cycle(self):
        self.records.clear()
        self.deadline = None
        self.expired = False
        self.phase_complete = False

    def record(self, page):
        if page not in self.records:
            self.records[page] = dict(tab_id=self.automation.tab_metadata(page)['tab_id'],
                                      state='NOT_VERIFIED', subjects=set())
        return self.records[page]

    def invalidate(self, page):
        if self.phase_complete:
            self.deadline = None
            self.expired = False
            self.phase_complete = False
        record = self.record(page)
        record.update(state='RELOGIN_REQUIRED', subjects=set())

    def remaining(self):
        return max(0.0, self.deadline - self.clock()) if self.deadline is not None else self.LIMIT

    async def bounded(self, operation, seconds=4.0):
        remaining = self.remaining()
        if remaining <= 0:
            raise asyncio.TimeoutError()
        token = _RECOVERY_TASK_OWNER.set(asyncio.current_task())
        try:
            return await asyncio.wait_for(operation(), timeout=min(seconds, remaining))
        finally:
            _RECOVERY_TASK_OWNER.reset(token)

    async def step(self, page, subject, paired):
        a = self.automation
        record = self.record(page)
        state = await a._fast_start_state(page)
        if state.get('closed'):
            return
        if state.get('blocked') or state.get('session_expired') or state.get('logged_out') or state.get('password'):
            record['state'] = 'RELOGIN_REQUIRED'
            return
        if state.get('unknown'):
            return
        # Never dismiss an authentication popup before both students are confirmed.
        if paired and state.get('names', 0) < 2:
            record['state'] = 'FRIEND_LOGIN_PENDING'
            return
        if paired and state.get('friend_modal'):
            record['state'] = 'FRIEND_LOGIN_PENDING'
            cross = page.locator(self.CLOSE_FRIEND).first
            if await cross.count():
                await _tab_operation(cross, 'click', timeout=900, no_wait_after=True)
                await cross.wait_for(state='hidden', timeout=900)
            return  # re-inspect on next pass; a click is not proof of readiness
        if state.get('friend_modal'):
            return
        if state.get('ready'):
            record['subjects'].add(subject)
            record['state'] = 'INITIALIZATION_VERIFIED'
            a._setup_failed_pages.discard(id(page))
            return
        record['state'] = 'MATH_PENDING' if subject == 'Math' else 'HINDI_PENDING'
        # The currently scheduled subject is authoritative. Do not select another
        # subject or complete an assessment to reach its initialization screen.
        action = ('vishay' if state.get('vishay') else 'topic' if state.get('topics', 0) >= 3 else None) if subject == 'Math' else ('learn' if state.get('learn') else None)
        if action is None and state.get('progression'):
            action = 'progress'
        if action:
            choice = None
            if action == 'topic':
                identity = a.tab_metadata(page)['tab_id']
                choice = a._math_topic_choices.setdefault(identity, random.randrange(3))
            await a._fast_start_click(page, action, choice)

    async def run(self, subject, targets=None):
        a = self.automation
        targets = list(a._all_tracked_tabs() if targets is None else targets)
        pages = list(dict.fromkeys(p for p, _ in targets if not p.is_closed()))
        pending = [p for p in pages if subject not in self.record(p)['subjects']]
        if not pending:
            return 0
        if any(self.record(p)['state'] == 'RECOVERY_FAILED' for p in pending):
            return len(pending)  # explicit new cycle/relogin required; no repeated retry bursts
        if self.deadline is None:
            self.deadline = self.clock() + self.LIMIT
        paired = {e['page'] for e in a.pairing_open}
        for page in pending:
            a._setup_failed_pages.add(id(page))
        # Round-robin bounded slices: a slow tab never consumes the whole phase.
        for attempt in range(8):
            if not pending or self.remaining() <= 0 or self.expired:
                break
            for page in list(pending):
                if self.remaining() <= 0:
                    break
                if page.is_closed():
                    pending.remove(page)
                    self.records.pop(page, None)
                    continue
                try:
                    await self.bounded(lambda: self.step(page, subject, page in paired))
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    a.tech('RECOVERY_STEP', page=page, result='PENDING', error_type=type(error).__name__)
                if subject in self.record(page)['subjects']:
                    pending.remove(page)
            if pending and self.remaining() > 0:
                await asyncio.sleep(min(.25, self.remaining()))
        if self.remaining() <= 0:
            self.expired = True
        for page in pending:
            self.record(page)['state'] = 'RECOVERY_FAILED'
        if pending:
            a.log_milestone(f'Initialization needs attention on {len(pending)} tab(s). '
                            + ('Shared seven-minute deadline expired.' if self.expired else 'Bounded recovery attempts exhausted.'))
            a.tech('RECOVERY_INCOMPLETE', tab_ids=[self.record(p)['tab_id'] for p in pending], expired=self.expired)
        else:
            self.phase_complete = all(r['state'] == 'INITIALIZATION_VERIFIED' for r in self.records.values())
        return len(pending)

