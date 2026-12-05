"""Reproducible, asserted edits to the supplied v1.2.6 single-file package."""
import ast
import hashlib
import json
from pathlib import Path
import textwrap
import zipfile

ROOT = Path(__file__).resolve().parents[1]
source = (ROOT / 'baseline/platforms/windows/mindspark_bot.py').read_text(encoding='utf-8')


def replace(old, new, count=1):
    global source
    assert source.count(old) == count, (old[:100], source.count(old), count)
    source = source.replace(old, new)


def method(cls, name, body=None, transform=None):
    global source
    tree = ast.parse(source)
    parent = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls) if cls else tree
    node = next(n for n in parent.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    lines = source.splitlines(keepends=True)
    old = ''.join(lines[node.lineno - 1:node.end_lineno])
    new = transform(old) if transform else textwrap.indent(textwrap.dedent(body).strip() + '\n', '    ' if cls else '')
    source = ''.join(lines[:node.lineno - 1]) + new + ''.join(lines[node.end_lineno:])


def remove_unreachable(text):
    tree = ast.parse(textwrap.dedent(text))
    class Prune(ast.NodeTransformer):
        def generic_visit(self, node):
            super().generic_visit(node)
            for field in ('body', 'orelse', 'finalbody'):
                statements = getattr(node, field, None)
                if isinstance(statements, list):
                    for index, statement in enumerate(statements):
                        if isinstance(statement, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                            setattr(node, field, statements[:index + 1]); break
            return node
    return textwrap.indent(ast.unparse(Prune().visit(tree)) + '\n', '    ')


replace("APP_VERSION = '1.2.6'", "APP_VERSION = '1.2.9'")
replace("BUILD_ID = '20261016_BatchedLogs_25MBArchives'", "BUILD_ID = '20261126_ScopedCertificateBypass'")
replace('pip install playwright openpyxl opencv-python numpy pillow', 'pip install playwright==1.57.0 openpyxl pillow requests')
replace('python Mindspark_Bot_FullAuto.py', 'python mindspark_bot.py')
proxy_pool = json.loads((ROOT / 'src/proxy_pool.json').read_text(encoding='utf-8'))
assert len(proxy_pool) == 15 and len({entry['endpoint'] for entry in proxy_pool}) == 15
modules = '\n\n'.join((ROOT / 'src' / name).read_text(encoding='utf-8') for name in ('ip_manager.py', 'certificate_policy.py', 'proxy_groups.py', 'workflow_recovery.py'))
modules = modules.replace('BUNDLED_PROXY_POOL = []', 'BUNDLED_PROXY_POOL = ' + repr(proxy_pool))
replace('class SupportReporter:', modules + '\n\nclass SupportReporter:')

# Only explicitly submitted reports may enter or leave the spool, including old queues.
method('SupportReporter', 'queue', '''
def queue(self, subject, question_type, label, screenshot, page_html, code, logs, browser_details=None):
    self.log('Internal diagnostic kept locally; automatic upload disabled.')
    return None
''')
replace("with open(os.path.join(folder,'metadata.json'),encoding='utf-8') as f:metadata=json.load(f)", "with open(os.path.join(folder,'metadata.json'),encoding='utf-8') as f:metadata=json.load(f)\n                    if metadata.get('kind') != 'manual':\n                        continue  # legacy internal reports stay local and are never uploaded")
replace("def queue_report(self, metadata, attachments):", "def queue_report(self, metadata, attachments):\n        if metadata.get('kind') != 'manual':\n            raise ValueError('Only deliberately submitted manual reports may be uploaded')")
method(None, '_capture_unknown_question', '''
async def _capture_unknown_question(automation, page, label, subject, question_type):
    automation.tech('UNKNOWN_QUESTION_LOCAL', page=page, subject=subject, question_type=question_type)
''')
method(None, '_report_unknown_once', '''
def _report_unknown_once(automation, page, label, subject, question_type):
    if not hasattr(automation, '_support_reported_pages'):
        automation._support_reported_pages = weakref.WeakSet()
    if page not in automation._support_reported_pages:
        automation._support_reported_pages.add(page)
        automation.tech('UNKNOWN_QUESTION_LOCAL', page=page, subject=subject, question_type=question_type)
''')
replace('DISCORD_AUTO_REPORT_ERRORS = True', 'DISCORD_AUTO_REPORT_ERRORS = False')
method('DiscordReporter', 'auto_report_error', '''
def auto_report_error(self, error, traceback_str=None, context='Unknown Context', app=None):
    self.write_local_log(sanitize_log(f'CRASH in {context}: {error}\\n{traceback_str or ""}'))
''')
replace("support=getattr(app,'support_reporter',None)\n        if support is None", "if report_type != 'user_report':\n            self.write_local_log(sanitize_log(str(error or user_note or report_type)))\n            return False, 'Internal diagnostics stay local. Use Report a problem to submit a report.'\n        support=getattr(app,'support_reporter',None)\n        if support is None")

# Protect SOCKS URLs as well as HTTP(S) in every diagnostic sink.
replace("'https?://[^\\\\s\\\\\"\\'<>]+'", "'(?:https?|socks[45])://[^\\\\s\\\\\"\\'<>]+'")

# Fixed palette, no image processing for modal backdrops, no timed decoration.
replace('GUI_LIGHT_MODE = False', 'GUI_LIGHT_MODE = True')
tree = ast.parse(source)
theme = next(n for n in tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'GUI_THEMES' for t in n.targets))
palette = ast.literal_eval(theme.value)['current']
replace(ast.get_source_segment(source, theme), 'GUI_THEMES = ' + repr({'current': palette}))
method('App', '_load_appearance', '''
def _load_appearance(self):
    self._theme_key = 'current'
    self.C.update(GUI_THEMES['current'])
''')
for name in ('_save_appearance', '_paint_theme_swatches', '_open_theme_picker', '_select_theme', '_apply_palette'):
    method('App', name, transform=lambda old: '')
replace("[('Change theme',self._open_theme_picker),", "[('Proxy settings',self._open_proxy_settings),")
method('App', '_animate_window_open', 'def _animate_window_open(self, window):\n    return')
method('App', '_pulse_status_panel', 'def _pulse_status_panel(self):\n    return')
method('App', '_animate_button_color', 'def _animate_button_color(self, button, target, steps=1):\n    button.config(bg=target, activebackground=target)')
method('RoundedButton', '_hover', '''
def _hover(self, active):
    if self.cget('state') == 'disabled': return
    if self._hover_job:
        self.after_cancel(self._hover_job)
        self._hover_job = None
    base = tuple(int(self._color[i:i+2], 16) for i in (1,3,5))
    target = tuple(min(255, int(v+(255-v)*.13)) for v in base) if active else base
    self._paint('#' + ''.join(f'{v:02x}' for v in target))
''')
method('ThemeDropdown', '_toggle', transform=lambda old: old[:old.index('        frames=')] + "        self._popup.place(x=x,y=y,width=w,height=h)\n        self._popup.lift()\n        return 'break'\n")
method('App', '_show_browser_install_progress', transform=lambda old: old[:old.index('        def animate(')] + "        tk.Label(spinner, text='…', bg=self.C['panel'], fg=self.C['green']).pack()\n")
method('App', '_begin_startup_browser_setup', transform=lambda old: old.replace("old.get('version') == APP_VERSION and old.get('complete')", "old.get('version') in ('1.2.6', '1.2.7', '1.2.8', APP_VERSION) and old.get('complete')").replace("mode='indeterminate'", "mode='determinate'").replace('        spinner.start(12)', '        spinner.configure(value=0)'))
method('App', '_browser_setup_progress', transform=lambda old: old.replace("bar.configure(mode='indeterminate', value=0)", "bar.configure(mode='determinate', value=0)").replace('                        bar.start(15)', '                        bar.configure(value=0)'))
method('App', '_ensure_modal_backdrop', '''
def _ensure_modal_backdrop(self):
    backdrop = getattr(self, '_modal_backdrop', None)
    if backdrop is None or not backdrop.winfo_exists():
        backdrop = tk.Canvas(self.root, bg=self.C['bg'], highlightthickness=0)
        self._modal_backdrop = backdrop
        self._modal_backdrop_image = self._modal_backdrop_source = None
        self._modal_backdrop_palette = None
        self._modal_backdrop_masks = {}
        backdrop.bind('<MouseWheel>', self._scroll_modal)
    backdrop.place(x=0,y=0,relwidth=1,relheight=1)
    tk.Misc.lift(backdrop)
''')
method('App', '_render_modal_backdrop_theme', '''
def _render_modal_backdrop_theme(self, key=None, palette=None):
    backdrop = getattr(self, '_modal_backdrop', None)
    if backdrop is not None and backdrop.winfo_exists():
        backdrop.configure(bg=self.C['bg'])
''')
method('App', '_build_modal_backdrop_masks', transform=lambda old: '')
replace('segments=[b+(t-b)*.6 if not GUI_LIGHT_MODE and index<24 and abs(t-b)>.002 else t for b,t in zip(before,target_segments)]', 'segments=list(target_segments)')
replace('self._queue_effect_job=self.root.after(24,self._render_full_auto_queue) if animate else None', 'self._queue_effect_job=None')

# Per-context proxy binding; no changes to direct mode launch behavior.
replace('self._tab_metadata = {}', 'self._tab_metadata = weakref.WeakKeyDictionary()\n        self.recovery = WorkflowRecovery(self)\n        self.ip_manager = IPManager(Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "MindsparkBot" / "proxy_config.json", log_milestone or log_detail)')
replace('self.owner = {}', 'self.owner = weakref.WeakKeyDictionary()')
replace('self._observed_dialog_pages = set()', 'self._observed_dialog_pages = weakref.WeakSet()')
method('Automation', '_pause_gate', transform=lambda old: old.replace("current is not self._security_phase_owner", "current is not self._security_phase_owner and _RECOVERY_TASK_OWNER.get() is not self._security_phase_owner").replace("current is not self._relog_recovery_owner", "current is not self._relog_recovery_owner and _RECOVERY_TASK_OWNER.get() is not self._relog_recovery_owner"))
for name in ('prepare', '_prepare_chromium_profiles'):
    method('BrowserFleet', name, transform=lambda old: old.replace('context = await browser.new_context(viewport=None)', 'context = await self.automation.ip_manager.grouped_context(browser, viewport=None)'))
# Never continue to other browsers/proxies after a proxy failure.
method('BrowserFleet', 'prepare', transform=lambda old: old.replace('                if name == primary:\n                    self.capacity = 0\n                    raise RuntimeError', '                if isinstance(exc, ProxyUnavailable):\n                    raise\n                if name == primary:\n                    self.capacity = 0\n                    raise RuntimeError'))
replace('self.context = await browser.new_context(viewport=None)', 'self.context = await self.ip_manager.grouped_context(browser, viewport=None)')
replace('        self.context = await self.ip_manager.grouped_context(browser, viewport=None)', '''        try:
            self.context = await self.ip_manager.grouped_context(browser, viewport=None)
        except BaseException:
            await browser.close()
            self.browser = None
            await self.playwright.stop()
            self.playwright = None
            raise''')
# Native groups share existing browser processes and allocate only three tabs
# per proxy context. All closed-tab recovery paths explicitly preserve context.
for channel in (True, False):
    old = 'self.playwright.chromium.launch(headless=False, ' + ('channel=channel, ' if channel else '') + 'args=LAUNCH_ARGS)'
    new = 'self.playwright.chromium.launch(**_group_launch_options(dict(headless=False, ' + ('channel=channel, ' if channel else '') + 'args=LAUNCH_ARGS)))'
    replace(old, new)
method('BrowserFleet', '_launch_args', transform=lambda old: old.replace("return self.automation.playwright.firefox, {'headless': False}", "raise RuntimeError('Native proxy tab groups require a Chromium-based browser')").replace('return self.automation.playwright.chromium, kw', 'return self.automation.playwright.chromium, _group_launch_options(kw)'))
method('BrowserFleet', '_prepare_chromium_profiles', transform=lambda old: old.replace('headless=False, args=LAUNCH_ARGS)', '**_group_launch_options(dict(headless=False, args=LAUNCH_ARGS)))').replace('                if index == 0:', '                if isinstance(exc, ProxyUnavailable):\n                    raise\n                if index == 0:'))
replace("                self.status[name] = 'Missing compatible executable'\n                if isinstance(exc, ProxyUnavailable):\n                    raise", "                self.status[name] = 'Missing compatible executable'")
replace("await self.context.new_page(like=page) if self.fleet else await self.context.new_page()", "await self.context.new_page(like=page)", count=2)
replace("await self.context.new_page(like=entry['page']) if self.fleet else await self.context.new_page()", "await self.context.new_page(like=entry['page'])")
method('BrowserFleet', 'new_page', transform=lambda old: old.replace("await slot['context'].new_page()", "await slot['context'].new_page(like=like)"))
method('BrowserFleet', '_register_windows_layout', transform=lambda old: old.replace("_BROWSER_WINDOW_FOREGROUND.register_layout(slot['context'], index, len(self.slots))", "slot['context'].register_layout(index, len(self.slots))"))
method('Automation', 'tab_metadata', transform=lambda old: old.replace("        return self._tab_metadata[page]", "        self._tab_metadata[page].update(proxy_id=getattr(page, '_mindspark_proxy_id', None),\n                                        proxy_group=getattr(page, '_mindspark_group_label', 'P0'))\n        return self._tab_metadata[page]"))
# Full-batch Internet Down recovery must retain account-to-context bindings too,
# even when a subset of the original accounts is rebuilt in a different order.
replace('    async def preload_tabs(self, count, max_parallel):', '''    def recovery_proxy_pages(self, plan):
        individuals = {e['username']: e['page'] for e in self.normal_open}
        pairs = {(e['pair']['s1']['username'], e['pair']['s2']['username']): e['page']
                 for e in self.pairing_open}
        pages = [individuals.get(e['username']) for e in plan['individuals']]
        pages += [pairs.get((e['s1']['username'], e['s2']['username'])) for e in plan['pairs']]
        # During Step 0 an account may not yet be attached to its preloaded page.
        pending = list(self.preloaded_pages)
        return [page if page is not None else (pending[i] if i < len(pending) else None)
                for i, page in enumerate(pages)]

    async def preload_tabs(self, count, max_parallel, recovery_pages=None):''')
method('Automation', 'preload_tabs', transform=lambda old: old.replace('page = await self.context.new_page()', 'original = recovery_pages[i] if recovery_pages is not None else None\n                    page = await self.context.new_page(like=original)'))
method('App', '_activate_internet_down', transform=lambda old: old.replace('        self._internet_is_down = True', '''        if self._internet_recovery_plan is not None:
            self._internet_recovery_plan = dict(self._internet_recovery_plan)
            self._internet_recovery_plan['_proxy_recovery_pages'] = self.automation.recovery_proxy_pages(self._internet_recovery_plan)
        self._internet_is_down = True'''))
method('App', '_prepare_full_auto_session', transform=lambda old: old.replace('preloaded_count = await self.automation.preload_tabs(total_needed, 10)', '''recovery_pages = plan.get('_proxy_recovery_pages') if recovery else None
        if recovery_pages is not None and len(recovery_pages) != total_needed:
            self.log_milestone('Recovery proxy bindings are incomplete; the batch remains paused.')
            return 'setup_paused'
        preloaded_count = await self.automation.preload_tabs(total_needed, 10, recovery_pages=recovery_pages)
        if recovery_pages is not None and preloaded_count != total_needed:
            self.log_milestone('Recovery could not reopen every original proxy context; the batch remains paused.')
            return 'setup_paused' '''))
method('Automation', 'close_all_bot_tabs', transform=lambda old: old.replace('                for page in open_pages:\n                    await close_one(page)', '                for offset in range(0, len(open_pages), 4):\n                    await asyncio.gather(*(close_one(page) for page in open_pages[offset:offset + 4]))'))
# Fail closed at every browser operation after network rejection, even if callers catch errors.
replace("page = _tab_operation_page(target, _focus_page)\n    async with", "page = _tab_operation_page(target, _focus_page)\n    if method_name != 'close' and getattr(page.context, '_mindspark_network_failed', False):\n        raise ProxyUnavailable('Proxy context is paused; explicit retry or return to Same is required')\n    async with")

# Preserve metadata on a closed page weakly for same-slot replacements; release strong trackers.
replace("self._observed_dialog_pages.add(page)\n", "self._observed_dialog_pages.add(page)\n            page.on('close', lambda: self._release_page_state(page))\n")
replace("if _is_locked_account_url(page.url):\n                    self._locked_pending_pages.add(page)", "if _is_session_expired_url(page.url):\n                    self.recovery.invalidate(page)\n                if _is_locked_account_url(page.url):\n                    self._locked_pending_pages.add(page)")
extra = '''
    def _release_page_state(self, page):
        token = id(page)
        self.recovery.records.pop(page, None)
        self._observed_dialog_pages.discard(page)
        for name in ('_pending_tab_operations', '_last_tab_actions', '_last_login_actions', '_page_auth_account'):
            getattr(self, name).pop(token, None)
        self._password_readiness.pop(page, None)
        for friend in (False, True):
            self._login_submissions.discard((page, friend))
            self._login_image_progress.pop((page, friend), None)
        self._locked_pending_pages.discard(page)
        if not getattr(self, '_session_recovery_active', False) and not self.relog_recovery_active and not self.security_phase_active:
            self.forget_closed_session_page(page)
        for name in ('_setup_failed_pages', '_confirmed_status_recovery_pages', '_security_inactivity_pages', '_security_no_internet_pages', '_answer_submit_blocked_pages'):
            getattr(self, name).discard(token)

    async def _recover_session_expired(self, checkpoint, subject_id=None, targets=None):
        if self._session_recovery_active or self.security_phase_active:
            return (0, 0)
        # Cached URLs are sufficient to discover expiration; do not focus every healthy tab.
        candidates = [(p, label) for p, label in (targets if targets is not None else self._all_tracked_tabs())
                      if not p.is_closed() and _is_session_expired_url(p.url)]
        if not candidates:
            return (0, 0)
        if self.recovery.deadline is None:
            self.recovery.deadline = self.recovery.clock() + self.recovery.LIMIT
        if self.recovery.expired or self.recovery.remaining() <= 0:
            self.recovery.expired = True
            return (0, 0)
        try:
            return await self.recovery.bounded(lambda: self._recover_session_expired_legacy(checkpoint, subject_id, candidates), seconds=self.recovery.remaining())
        except asyncio.TimeoutError:
            self.recovery.expired = True
            for page, _ in candidates:
                self._setup_failed_pages.add(id(page))
            self.log_milestone('Shared seven-minute recovery deadline expired; unfinished tabs need attention.')
            return (0, 0)

'''
method('Automation', '_recover_session_expired', transform=lambda old: old.replace('def _recover_session_expired(', 'def _recover_session_expired_legacy('))
replace('    def reset_state(self):', extra + '    def reset_state(self):')
replace('        self._session_expired_attempts.clear()', '        self.recovery.new_cycle()\n        self._session_expired_attempts.clear()')
# Other existing relog paths share the same deadline; nested child tasks retain
# the parent's pause-gate permission via the recovery context variable.
method('Automation', 'relog_inactive_full_auto', transform=lambda old: old.replace('def relog_inactive_full_auto(', 'def _relog_inactive_legacy('))
replace('    async def _relog_inactive_legacy(', '''    async def relog_inactive_full_auto(self, subject_id, subject, detected_page_ids=None):
        if self.recovery.phase_complete:
            self.recovery.deadline = None
            self.recovery.phase_complete = False
        if self.recovery.deadline is None:
            self.recovery.deadline = self.recovery.clock() + self.recovery.LIMIT
        if self.recovery.expired or self.recovery.remaining() <= 0:
            self.recovery.expired = True
            return (0, 0)
        try:
            return await self.recovery.bounded(lambda: self._relog_inactive_legacy(subject_id, subject, detected_page_ids), seconds=self.recovery.remaining())
        except asyncio.TimeoutError:
            self.recovery.expired = True
            self.log_milestone('Shared recovery deadline expired; relogin requires attention.')
            return (0, 0)

    async def _relog_inactive_legacy(''')
method('Automation', 'close_leftover_friend_popup_two_passes', '''
async def close_leftover_friend_popup_two_passes(self):
    # WorkflowRecovery closes only the scoped popup after both names are verified.
    return 0
''')
method('Automation', 'hindi_start_all', '''
async def hindi_start_all(self, targets=None):
    targets = list(targets) if targets is not None else self._all_tracked_tabs()
    individual, paired = self._tracked_kind_counts(targets)
    pending = await self.recovery.run('Hindi', targets)
    return individual, paired, pending, 0
''')
method('Automation', 'math_start_all', '''
async def math_start_all(self, targets=None, full_auto_hindi_pacing=False):
    targets = list(targets) if targets is not None else self._all_tracked_tabs()
    individual, paired = self._tracked_kind_counts(targets)
    pending = await self.recovery.run('Math', targets)
    return individual, paired, pending, 0, 0, [0, 0, 0]
''')
# Preserve queue counts rather than passing an unverified batch into the answer engine.
replace('                answer_coro = self.automation.answer_math_all', "                pending = await self.automation.recovery.run(subject)\n                if pending:\n                    return (completed_cycles, 'setup_paused')\n                if any(getattr(p.context, '_mindspark_network_failed', False) for p, _ in self.automation._all_tracked_tabs() if not p.is_closed()):\n                    return (completed_cycles, 'setup_paused')\n                answer_coro = self.automation.answer_math_all")
replace("            if status == 'retry_session':", "            if status == 'setup_paused':\n                self.log_milestone('Workflow paused for attention. Tabs and queue counts are preserved.')\n                return (max(0, completed_sessions - 1), 'setup_paused')\n            if status == 'retry_session':")
method('App', '_full_auto_queue_loop', transform=lambda old: old.replace("            while (status == 'retry_session'", "            while (status == 'retry_session'\n                   and continuation_attempt < 2").replace("            if status == 'retry_session':\n", "            if status == 'retry_session':\n                self.log_milestone('Two continuation attempts failed; explicit intervention required. Queue counts are unchanged.')\n                return (max(0, completed_sessions - 1), 'setup_paused')\n").replace("                self.log_milestone(f'Full Auto: non-terminal status", "                return (completed_sessions, 'setup_paused')\n                self.log_milestone(f'Full Auto: non-terminal status"))
method('App', '_full_auto_queue_loop', transform=remove_unreachable)
# Student 1 must be confirmed before Friend Login. Do not authenticate the friend
# on a page whose first student/subject initialization has not completed.
method('App', '_prepare_full_auto_session', transform=lambda old: old.replace('        if is_pairing:\n', "        if subject_success < tracked_after_login or pending_setup_ids:\n            self.log_milestone('Student 1 initialization needs attention before Friend Login. Queue counts are preserved.')\n            return 'setup_paused'\n        if is_pairing:\n", 1))
method('App', '_full_auto_sequence', transform=lambda old: old.replace('        if not await self._prepare_full_auto_session(plan, subject_id, subject):', "        prepared = await self._prepare_full_auto_session(plan, subject_id, subject)\n        if prepared == 'setup_paused':\n            return (0, 'setup_paused')\n        if not prepared:"))
method('App', '_full_auto_recovery_sequence', transform=lambda old: old.replace('        if not await self._prepare_full_auto_session(plan, subject_id, subject, recovery=True):', "        prepared = await self._prepare_full_auto_session(plan, subject_id, subject, recovery=True)\n        if prepared == 'setup_paused':\n            return (max(0, cycle_number - 1), 'setup_paused')\n        if not prepared:"))
method('App', '_full_auto_recovery_sequence', transform=lambda old: old.replace('        prepared = await self._prepare_full_auto_session(plan, subject_id, subject, recovery=True)', '''        recovery_state = self.automation.recovery
        if recovery_state.deadline is None:
            recovery_state.deadline = recovery_state.clock() + recovery_state.LIMIT
        if recovery_state.expired or recovery_state.remaining() <= 0:
            return (max(0, cycle_number - 1), 'setup_paused')
        try:
            prepared = await recovery_state.bounded(
                lambda: self._prepare_full_auto_session(plan, subject_id, subject, recovery=True),
                seconds=recovery_state.remaining())
        except asyncio.TimeoutError:
            recovery_state.expired = True
            for page, _ in self.automation._all_tracked_tabs():
                if not page.is_closed() and subject not in recovery_state.record(page)['subjects']:
                    recovery_state.record(page)['state'] = 'RECOVERY_FAILED'
                    self.automation._setup_failed_pages.add(id(page))
            self.log_milestone('Recovery preparation exceeded its shared seven-minute deadline. Queue counts are unchanged.')
            return (max(0, cycle_number - 1), 'setup_paused')'''))

# UI integrations.
replace('        self.full_auto_frame = body', '''        self.full_auto_frame = body
        network_row = tk.Frame(body, bg=self.C['panel'])
        network_row.pack(fill='x', pady=(0, 8))
        tk.Label(network_row, text='I.P', bg=self.C['panel'], fg=self.C['text'], font=(GUI_FONT, 9, 'bold')).pack(side='left', padx=(2, 8))
        self.ip_mode_var = tk.StringVar(value=self.automation.ip_manager.mode)
        self.ip_mode_box = ttk.Combobox(network_row, textvariable=self.ip_mode_var, values=('Same', 'Multiple'), state='readonly', width=10, style='Dark.TCombobox')
        self.ip_mode_box.pack(side='left')
        self.ip_mode_box.bind('<<ComboboxSelected>>', self._on_ip_changed)''')
replace('        self._full_auto_running = bool(running)', "        self._full_auto_running = bool(running)\n        self.ip_mode_box.configure(state='disabled' if running else 'readonly')")
replace('    def _open_settings(self):', (ROOT / 'src/network_ui.py').read_text(encoding='utf-8') + '\n\n    def _open_settings(self):')
method('App', 'on_full_auto', transform=lambda old: old.replace('    def on_full_auto(self):\n', "    def on_full_auto(self):\n        if getattr(self, '_network_working', False):\n            self.log_milestone('Wait for proxy validation to finish before starting.')\n            return\n"))
replace('self._active_multi_requested_limit = 24', 'self._active_multi_requested_limit = 6')
replace('self.full_auto_tab_limit_var = tk.IntVar(value=24)', 'self.full_auto_tab_limit_var = tk.IntVar(value=6)')
replace('self._full_auto_tab_limit_value = 24', 'self._full_auto_tab_limit_value = 6', count=2)

# Bound the GUI backlog separately from the full disk log (already written first).
replace('self._detail_pending = queue.SimpleQueue()', 'self._detail_pending = deque(maxlen=2000)')
replace('self._detail_pending.put(record)', 'self._detail_pending.append(record)')
method('App', '_drain_detail_records', transform=lambda old: old.replace('self._detail_pending.get_nowait()', 'self._detail_pending.popleft()').replace('except queue.Empty:', 'except IndexError:'))
method('App', '_set_pairing_state_from_schedule', transform=lambda old: old.replace("        self.pairing_var.set('Yes' if enabled else 'No')", "        if current != enabled:\n            self.pairing_var.set('Yes' if enabled else 'No')").replace('        try:\n            self.pairing_status_var', '        if current == enabled:\n            return False\n        try:\n            self.pairing_status_var'))
method('App', '_refresh_pairing_schedule_visuals', transform=lambda old: old.replace('        try:\n', "        signature = (sunday, allowed, enabled)\n        if getattr(self, '_pairing_visual_signature', None) == signature:\n            return\n        self._pairing_visual_signature = signature\n        try:\n", 1))

compile(source, 'mindspark_bot.py', 'exec')
out = ROOT / 'release'
out.mkdir(exist_ok=True)
payload = source.encode('utf-8')
(out / 'mindspark_bot.py').write_bytes(payload)
manifest = json.loads((ROOT / 'baseline/manifest.json').read_text(encoding='utf-8'))
manifest.update(version='1.2.9', notes='\n'.join((
    '• Automatic Mindspark certificate bypass',
    '• Separate proxy group windows',
    '• Proxy retained during recovery',
    '• Site specific bypass setting',
    '• All answering handlers unchanged',
)))
entry = manifest['platforms']['windows']['files'][0]
entry.update(sha256=hashlib.sha256(payload).hexdigest(), size=len(payload))
(out / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
package = out / 'MAACC_Bot_Windows_Update_v1.2.9_CertificateBypass_20261126.msupdate'
with zipfile.ZipFile(package, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
    for name, data in [('manifest.json', json.dumps(manifest, indent=2).encode()), (entry['archive_path'], payload)]:
        item = zipfile.ZipInfo(name, date_time=(2026, 11, 26, 0, 0, 0)); item.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(item, data)
metadata = dict(version='1.2.9', os='Windows', remote_protocol=1, size=package.stat().st_size,
                sha256=hashlib.sha256(package.read_bytes()).hexdigest(), filename=package.name,
                url=None, published=False)
(out / 'update-metadata.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
latest = dict(format=1, product='Mindspark Bot', version='1.2.9', remote_update_protocol=1,
              package_url=None, sha256=metadata['sha256'], size=metadata['size'], notes=manifest['notes'], os='Windows')
(out / 'Windows-latest.local.json').write_text(json.dumps(latest, indent=2), encoding='utf-8')
published_feed = dict(latest, package_url='https://github.com/Noodlee-4767/Windows-MAACC-Updates/releases/download/v' + latest['version'] + '/' + package.name)
(out / 'Windows-latest.json').write_text(json.dumps(published_feed, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
template = {'mode':'Same', 'mindspark_certificate_bypass':True, 'bundled_pool_revision':'20261125-india-15', 'proxy_pool':proxy_pool}
(out / 'proxy_config.template.json').write_text(json.dumps(template, indent=2), encoding='utf-8')
print(json.dumps(metadata, indent=2))
