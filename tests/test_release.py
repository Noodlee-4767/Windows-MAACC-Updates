import asyncio
import gc
import importlib.util
import json
import tempfile
import time
import unittest
import weakref
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('bot', ROOT / 'release/mindspark_bot.py')
bot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bot)


class Page:
    def __init__(self):
        self.closed = False
        self.context = SimpleNamespace(_mindspark_network_failed=False)
        self.url = 'https://learn.mindspark.in/content'

    def is_closed(self):
        return self.closed


class ProxyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.manager = bot.IPManager(Path(self.tmp.name) / 'proxy.json', Mock())

    def tearDown(self):
        self.tmp.cleanup()

    def test_template_and_migration(self):
        self.assertTrue(self.manager.config['mindspark_certificate_bypass'])
        self.assertEqual(self.manager.mode, 'Same')
        self.assertEqual(len(self.manager.config['proxy_pool']), 15)
        self.assertFalse(self.manager.path.exists())
        self.manager.save()
        self.assertEqual(bot.IPManager(self.manager.path, Mock()).mode, 'Same')
        self.assertEqual(len(self.manager.configured()), 15)
        self.assertEqual(sum(e['endpoint'].startswith('socks4:') for e in self.manager.configured()), 10)
        self.assertTrue(all(e['verification_status'] == 'NOT_VERIFIED' for e in self.manager.configured()))

    def test_certificate_bypass_migration_and_opt_out(self):
        self.manager.config.pop('mindspark_certificate_bypass')
        self.manager.save()
        self.assertTrue(bot.IPManager(self.manager.path, Mock()).config['mindspark_certificate_bypass'])
        self.manager.config['mindspark_certificate_bypass'] = False
        self.manager.save()
        self.assertFalse(bot.IPManager(self.manager.path, Mock()).config['mindspark_certificate_bypass'])

    def test_certificate_bypass_exact_origin(self):
        for url in ('https://learn.mindspark.in/login', 'https://learn.mindspark.in:443/'):
            self.assertTrue(bot.MindsparkCertificateBypass.permits(url))
        for url in ('http://learn.mindspark.in/', 'https://learn.mindspark.in:0/',
                    'https://learn.mindspark.in:444/', 'https://learn.mindspark.in.evil.test/',
                    'https://other.learn.mindspark.in/', 'https://ipwho.is/',
                    'https://user@learn.mindspark.in/', 'https://learn.mindspark.in@evil.test/',
                    'https://learn.mindspark.in:invalid/', None):
            with self.subTest(url=url):
                self.assertFalse(bot.MindsparkCertificateBypass.permits(url))

    async def test_certificate_bypass_opt_out_skips_cdp(self):
        self.manager.config['mindspark_certificate_bypass'] = False
        page = SimpleNamespace(context=SimpleNamespace(new_cdp_session=AsyncMock()))
        self.assertIsNone(await self.manager.configure_page_security(page))
        page.context.new_cdp_session.assert_not_awaited()

    def test_legacy_pool_migration_preserves_user_endpoints_and_mode(self):
        value = {'mode': 'Same', 'proxy_pool': [dict(id=f'IN-{i:02}', endpoint=None, enabled=False) for i in range(1,16)]}
        value['proxy_pool'][3].update(endpoint='http://custom.example:8080', enabled=False)
        self.manager.path.write_text(json.dumps(value))
        loaded = bot.IPManager(self.manager.path, Mock())
        self.assertEqual(loaded.mode, 'Same')
        self.assertEqual(loaded.config['proxy_pool'][3]['endpoint'], 'http://custom.example:8080')
        self.assertFalse(loaded.config['proxy_pool'][3]['enabled'])
        self.assertEqual(len(loaded.configured()), 14)
        loaded.config['proxy_pool'][0].update(endpoint=None, enabled=False)
        loaded.save()
        self.assertIsNone(bot.IPManager(loaded.path, Mock()).config['proxy_pool'][0]['endpoint'])

    def test_invalid_endpoints(self):
        for endpoint in ('localhost', 'ftp://a:80', 'http://a', 'http://a:99999',
                         'http://user:secret@a:80', 'http://a:80/path', 'socks5://a:80?x=1'):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                self.manager.proxy_options(dict(endpoint=endpoint))
        for entry in self.manager.config['proxy_pool']:
            entry['enabled'] = False
        with self.assertRaises(ValueError):
            self.manager.set_mode('Multiple')

    def test_protocols(self):
        for protocol in ('http', 'https', 'socks4', 'socks5'):
            endpoint = protocol + '://localhost:8080'
            self.assertEqual(self.manager.proxy_options(dict(endpoint=endpoint)), {'server': endpoint})
        with self.assertRaises(ValueError):
            self.manager.proxy_options(dict(endpoint='socks5://a:80', credential_dpapi='encrypted'))
        with self.assertRaises(ValueError):
            self.manager.proxy_options(dict(endpoint='socks4://a:80', credential_dpapi='encrypted'))

    async def test_corrupt_configuration_cannot_silently_go_direct(self):
        self.manager.path.write_text('{broken')
        broken = bot.IPManager(self.manager.path, Mock())
        browser = SimpleNamespace(new_context=AsyncMock())
        with self.assertRaises(bot.ProxyUnavailable):
            await broken.new_context(browser)
        browser.new_context.assert_not_awaited()
        broken.set_mode('Same')
        await broken.new_context(browser)
        browser.new_context.assert_awaited_once_with()

    def test_all_fifteen_slots_and_region_order(self):
        for entry in self.manager.config['proxy_pool']:
            entry.update(enabled=True, endpoint='http://localhost:8080')
        self.manager.config['proxy_pool'][14]['expected_region'] = 'Himachal Pradesh'
        self.manager.save()
        self.assertEqual(len(self.manager.configured()), 15)
        self.assertEqual(self.manager.configured()[0]['id'], 'IN-15')

    def test_dpapi_round_trip(self):
        secret = json.dumps({'username': 'private-user', 'password': 'private-password'})
        encrypted = bot._proxy_secret(secret)
        self.assertNotIn('private', encrypted)
        self.assertEqual(bot._proxy_secret(encrypted, decrypt=True), secret)

    async def test_same_has_no_validation_or_proxy(self):
        context = SimpleNamespace()
        browser = SimpleNamespace(new_context=AsyncMock(return_value=context))
        self.manager.validate_context = AsyncMock(side_effect=AssertionError('unexpected network check'))
        self.assertIs(await self.manager.new_context(browser, viewport=None), context)
        browser.new_context.assert_awaited_once_with(viewport=None)

    async def test_failure_closes_context_without_fallback(self):
        entry = self.manager.config['proxy_pool'][0]
        entry.update(endpoint='http://localhost:8080', enabled=True)
        self.manager.set_mode('Multiple')
        context = SimpleNamespace(close=AsyncMock())
        browser = SimpleNamespace(new_context=AsyncMock(return_value=context))
        self.manager.validate_context = AsyncMock(side_effect=bot.ProxyUnavailable('failed'))
        with self.assertRaises(bot.ProxyUnavailable):
            await self.manager.new_context(browser)
        browser.new_context.assert_awaited_once_with(proxy={'server': 'http://localhost:8080'})
        context.close.assert_awaited_once()

    async def test_country_validation(self):
        self.manager.config['mindspark_certificate_bypass'] = False
        entry = self.manager.config['proxy_pool'][0]
        entry.update(endpoint='http://localhost:8080', enabled=True)
        for country, address, success in [('IN', '8.8.8.8', True), ('US', '8.8.8.8', False), ('IN', '127.0.0.1', False)]:
            page = SimpleNamespace(goto=AsyncMock(return_value=SimpleNamespace(status=200)),
                                   url=self.manager.SITE_CHECK_URL,
                                   locator=Mock(return_value=SimpleNamespace(inner_text=AsyncMock(return_value=json.dumps(dict(success=True, ip=address, country_code=country, region='Punjab'))))), close=AsyncMock())
            session = SimpleNamespace(send=AsyncMock(), detach=AsyncMock())
            context = SimpleNamespace(new_page=AsyncMock(return_value=page), new_cdp_session=AsyncMock(return_value=session))
            if success:
                await self.manager.validate_context(context, entry)
                self.assertEqual(entry['reported_region'], 'Punjab')
            else:
                with self.assertRaises(bot.ProxyUnavailable):
                    await self.manager.validate_context(context, entry)
                self.assertEqual(entry['verification_status'], 'FAILED')
            page.close.assert_awaited_once()

    async def test_valid_india_exit_does_not_override_site_certificate_failure(self):
        self.manager.config['mindspark_certificate_bypass'] = False
        entry = self.manager.config['proxy_pool'][0]
        page = SimpleNamespace(goto=AsyncMock(side_effect=[SimpleNamespace(status=200), RuntimeError('net::ERR_CERT_AUTHORITY_INVALID')]),
            locator=Mock(return_value=SimpleNamespace(inner_text=AsyncMock(return_value=json.dumps(dict(success=True,ip='8.8.8.8',country_code='IN'))))),close=AsyncMock())
        session = SimpleNamespace(send=AsyncMock(),detach=AsyncMock())
        context = SimpleNamespace(new_page=AsyncMock(return_value=page),new_cdp_session=AsyncMock(return_value=session))
        with self.assertRaisesRegex(bot.ProxyCertificateError, 'Mindspark check: untrusted HTTPS certificate'):
            await self.manager.validate_context(context,entry)
        self.assertEqual(entry['verification_status'],'CERTIFICATE_ERROR')
        self.assertEqual(entry['target_status'],'CERTIFICATE_ERROR')
        session.send.assert_awaited_once_with('Emulation.setScriptExecutionDisabled', {'value':True})
        session.detach.assert_awaited_once()
        page.close.assert_awaited_once()

    async def test_site_redirect_or_rejection_is_not_verified(self):
        self.manager.config['mindspark_certificate_bypass'] = False
        for status, url in [(403,self.manager.SITE_CHECK_URL),(200,'https://unexpected.invalid/login')]:
            entry = self.manager.config['proxy_pool'][0]
            page=SimpleNamespace(url=url, goto=AsyncMock(side_effect=[SimpleNamespace(status=200),SimpleNamespace(status=status)]),
                locator=Mock(return_value=SimpleNamespace(inner_text=AsyncMock(return_value=json.dumps(dict(success=True,ip='8.8.8.8',country_code='IN'))))),close=AsyncMock())
            session=SimpleNamespace(send=AsyncMock(),detach=AsyncMock())
            context=SimpleNamespace(new_page=AsyncMock(return_value=page),new_cdp_session=AsyncMock(return_value=session))
            with self.assertRaises(bot.ProxyUnavailable):await self.manager.validate_context(context,entry)
            self.assertEqual(entry['target_status'],'FAILED')

    async def test_paused_context_blocks_operations(self):
        page = Page(); page.context._mindspark_network_failed = True
        with patch.object(bot, '_tab_operation_page', return_value=page):
            with self.assertRaises(bot.ProxyUnavailable):
                await bot._tab_operation(page, 'evaluate', '1')

    def test_log_redaction(self):
        for raw in ('socks4://user:secret@proxy:80', 'socks5://user:secret@proxy:80', 'https://user:secret@proxy:80'):
            self.assertNotIn('secret', bot.sanitize_log(raw))
        self.assertEqual(bot.sanitize_log({'credential_dpapi': 'secret'}), {'credential_dpapi': '[REDACTED]'})

    def test_group_helper_cache_does_not_keep_browser_alive(self):
        browser = Mock()
        ref = weakref.ref(browser)
        self.manager._group_helpers[browser] = bot.NativeProxyGroups(browser, Path(self.tmp.name)/'groups')
        del browser
        gc.collect()
        self.assertIsNone(ref())
        self.assertEqual(len(self.manager._group_helpers), 0)

    async def test_missing_primary_browser_has_actionable_error(self):
        fleet = bot.BrowserFleet(SimpleNamespace(playwright=object()), 'Windows')
        with patch.object(fleet, '_executable', return_value=None):
            with self.assertRaisesRegex(RuntimeError, 'primary browser is unavailable'):
                await fleet.prepare(3)

    async def test_bulk_close_is_bounded_and_concurrent(self):
        pages = [Page() for _ in range(9)]
        state = {'active':0, 'peak':0}
        async def close(page, method, **kwargs):
            self.assertEqual(method, 'close')
            state['active'] += 1
            state['peak'] = max(state['active'],state['peak'])
            await asyncio.sleep(.01)
            page.closed = True
            state['active'] -= 1
        automation = SimpleNamespace(context=SimpleNamespace(pages=pages), reset_state=Mock(), log_detail=Mock())
        with patch.object(bot, '_tab_operation', side_effect=close):
            self.assertEqual(await bot.Automation.close_all_bot_tabs(automation), 9)
        self.assertEqual(state['peak'], 4)
        automation.reset_state.assert_called_once()


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.pages = [Page(), Page()]
        self.a = SimpleNamespace(tab_metadata=lambda p: {'tab_id': str(id(p))},
            _all_tracked_tabs=lambda: [(p, '') for p in self.pages], pairing_open=[],
            _setup_failed_pages=set(), _math_topic_choices={}, tech=Mock(), log_milestone=Mock(),
            _fast_start_state=AsyncMock(return_value={'ready': True}), _fast_start_click=AsyncMock())
        self.r = bot.WorkflowRecovery(self.a)

    async def test_verified_tabs_never_requeried(self):
        self.assertEqual(await self.r.run('Hindi'), 0)
        count = self.a._fast_start_state.await_count
        self.assertEqual(await self.r.run('Hindi'), 0)
        self.assertEqual(self.a._fast_start_state.await_count, count)
        self.r.invalidate(self.pages[0])
        self.assertEqual(await self.r.run('Hindi'), 0)
        self.assertEqual(self.a._fast_start_state.await_count, count + 1)

    async def test_subjects_are_independent(self):
        await self.r.run('Hindi')
        await self.r.run('Math')
        self.assertEqual(self.a._fast_start_state.await_count, 4)
        self.assertEqual(self.r.record(self.pages[0])['subjects'], {'Hindi', 'Math'})

    async def test_only_pending_start_step_runs(self):
        self.pages = self.pages[:1]
        self.a._fast_start_state.side_effect = [{'learn': True}, {'progression': True}, {'ready': True}]
        self.assertEqual(await self.r.run('Hindi'), 0)
        self.assertEqual([c.args[1] for c in self.a._fast_start_click.await_args_list], ['learn', 'progress'])

    async def test_shared_deadline_cancels_slow_tab(self):
        self.r.LIMIT = .035
        self.a._fast_start_state = AsyncMock(side_effect=lambda p: None)
        async def slow(page):
            await asyncio.sleep(10)
            return {'ready': True}
        self.a._fast_start_state.side_effect = slow
        start = time.monotonic()
        self.assertEqual(await self.r.run('Hindi'), 2)
        self.assertLess(time.monotonic() - start, .2)
        deadline = self.r.deadline
        self.assertTrue(self.r.expired)
        self.assertEqual(await self.r.run('Hindi'), 2)
        self.assertEqual(self.r.deadline, deadline)

    async def test_closed_page_does_not_leak(self):
        page = Page(); reference = weakref.ref(page)
        self.r.record(page)
        del page; gc.collect()
        self.assertIsNone(reference())
        self.assertEqual(len(self.r.records), 0)

    async def test_unknown_never_marked_ready(self):
        self.r.LIMIT = .04
        self.a._fast_start_state.return_value = {'unknown': True}
        self.assertEqual(await self.r.run('Hindi'), 2)
        self.assertTrue(all(self.r.record(p)['state'] == 'RECOVERY_FAILED' for p in self.pages))

    async def test_friend_requires_authenticated_pair(self):
        self.pages = self.pages[:1]
        self.r.LIMIT = .04
        self.a.pairing_open = [{'page': self.pages[0]}]
        self.a._fast_start_state.return_value = {'ready': True, 'names': 1, 'friend_modal': True}
        self.assertEqual(await self.r.run('Hindi'), 1)
        self.a._fast_start_click.assert_not_awaited()

    async def test_successful_subject_survives_other_tab_timeout(self):
        self.r.LIMIT = .04
        async def state(page):
            if page is self.pages[0]: return {'ready': True}
            await asyncio.sleep(1)
        self.a._fast_start_state.side_effect = state
        self.assertEqual(await self.r.run('Hindi'), 1)
        self.assertEqual(self.r.record(self.pages[0])['state'], 'INITIALIZATION_VERIFIED')

    async def test_nested_recovery_respects_parent_pause_owner(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(bot.os.environ, {'LOCALAPPDATA':directory}):
            a = bot.Automation(Mock(), Mock())
        a.relog_recovery_active = True
        a._relog_recovery_owner = asyncio.current_task()
        a.recovery.deadline = time.monotonic() + .1
        await a.recovery.bounded(a._pause_gate)

    async def test_new_legitimate_relogin_rearms_completed_phase_only(self):
        await self.r.run('Hindi')
        self.assertTrue(self.r.phase_complete)
        self.r.invalidate(self.pages[0])
        self.assertIsNone(self.r.deadline)
        self.assertIn('Hindi', self.r.record(self.pages[1])['subjects'])
        self.r.deadline = self.r.clock()-1;self.r.expired = True
        self.r.invalidate(self.pages[0])
        self.assertTrue(self.r.expired)

    async def test_full_recovery_preparation_shares_deadline(self):
        self.r.LIMIT = .035
        self.a.recovery = self.r
        async def preparation(*args, **kwargs):
            await asyncio.sleep(10)
            return True
        app = SimpleNamespace(automation=self.a, _prepare_full_auto_session=preparation, log_milestone=Mock())
        result = await bot.App._full_auto_recovery_sequence(app, {}, 'MS4', 'Hindi', 2, 0)
        self.assertEqual(result, (1, 'setup_paused'))
        self.assertTrue(self.r.expired)
        self.assertEqual(len(self.a._setup_failed_pages), 2)

    async def test_completed_phase_allows_monitor_detected_relogin(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(bot.os.environ, {'LOCALAPPDATA':directory}):
            a = bot.Automation(Mock(), Mock())
        a.recovery.phase_complete = True
        a.recovery.deadline = time.monotonic()-10
        a._relog_inactive_legacy = AsyncMock(return_value=(1,0))
        self.assertEqual(await a.relog_inactive_full_auto('MS4', 'Hindi', {123}), (1,0))
        self.assertGreater(a.recovery.remaining(), 400)


class ReportingTests(unittest.TestCase):
    def test_automatic_report_cannot_upload(self):
        reporter = bot.DiscordReporter.__new__(bot.DiscordReporter)
        reporter.write_local_log = Mock()
        with patch.object(bot, 'requests') as network:
            reporter.auto_report_error('failure', app=SimpleNamespace())
            result = reporter.send_report('auto_error', error='failure')
            self.assertFalse(result[0])
            network.post.assert_not_called()
            self.assertEqual(reporter.write_local_log.call_count, 2)

    def test_queue_rejects_nonmanual(self):
        reporter = bot.SupportReporter.__new__(bot.SupportReporter)
        with self.assertRaises(ValueError):
            reporter.queue_report({'kind': 'bot_error'}, {})

    def test_old_internal_spool_is_not_uploaded_but_manual_is(self):
        with tempfile.TemporaryDirectory() as directory:
            reporter = bot.SupportReporter.__new__(bot.SupportReporter)
            reporter.spool = directory; reporter.log = Mock()
            reporter._device = {'device_token': 'test'}; reporter._lock = bot.threading.Lock()
            for identity, kind in [('a'*32, 'bot_error'), ('b'*32, 'manual')]:
                folder = Path(directory) / identity; folder.mkdir()
                (folder / 'metadata.json').write_text(json.dumps({'kind': kind}))
                (folder / 'diagnostics.txt').write_text('test')
            response = Mock(ok=True); response.json.return_value = {'report_id': 'manual-123'}
            with patch.object(bot.requests, 'post', return_value=response) as post:
                self.assertTrue(reporter.flush('b'*32)[0])
                reporter.flush()
                post.assert_called_once()
                self.assertEqual(json.loads(post.call_args.kwargs['data']['metadata'])['kind'], 'manual')
            self.assertTrue((Path(directory) / ('a'*32)).exists())


class PackageTests(unittest.TestCase):
    def test_every_replacement_preserves_context(self):
        import ast
        tree = ast.parse((ROOT/'release/mindspark_bot.py').read_text(encoding='utf-8'))
        methods = {'_replace_status_error_tab_for_relog', '_relog_inactive_legacy', '_recover_session_expired_legacy'}
        checked = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef) and node.name in methods:
                for call in ast.walk(node):
                    if isinstance(call,ast.Call) and isinstance(call.func,ast.Attribute) and call.func.attr=='new_page':
                        self.assertIn('like', {keyword.arg for keyword in call.keywords}, node.name)
                        checked.add(node.name)
        self.assertEqual(checked, methods)

    def test_original_payload_matches_supplied_manifest(self):
        import hashlib
        manifest=json.loads((ROOT/'baseline/manifest.json').read_text())
        payload=(ROOT/'baseline/platforms/windows/mindspark_bot.py').read_bytes()
        self.assertEqual(hashlib.sha256(payload).hexdigest(),manifest['platforms']['windows']['files'][0]['sha256'])

    def test_existing_updater_verifies_release(self):
        metadata = json.loads((ROOT / 'release/update-metadata.json').read_text())
        manifest, payload = bot._remote_module.verify_package(ROOT / 'release' / metadata['filename'], metadata, 'Windows')
        self.assertEqual(manifest['version'], '1.2.9')
        self.assertEqual(set(payload), {'mindspark_bot.py'})

    def test_answer_engine_unchanged(self):
        import ast
        before = ast.parse((ROOT / 'baseline/platforms/windows/mindspark_bot.py').read_text(encoding='utf-8'))
        after = ast.parse((ROOT / 'release/mindspark_bot.py').read_text(encoding='utf-8'))
        def handlers(tree):
            return {n.name: ast.dump(n, include_attributes=False) for n in ast.walk(tree)
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and ('answer' in n.name.lower() and n.name != '_auto_sequence')}
        self.assertEqual(handlers(before), handlers(after))

    def test_remote_updater_preserved(self):
        import ast
        original = ast.parse((ROOT/'baseline/platforms/windows/mindspark_bot.py').read_text(encoding='utf-8'))
        value = next(n.value.value for n in original.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='_REMOTE_SOURCE' for t in n.targets))
        self.assertEqual(value, bot._REMOTE_SOURCE)


if __name__ == '__main__':
    unittest.main(verbosity=2)
