"""Real Edge groups and SOCKS4 routing, using only loopback fixtures."""
import asyncio
import importlib.util
import json
from pathlib import Path
import select
import socket
import socketserver
import struct
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('group_bot', ROOT/'release/mindspark_bot.py')
bot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bot)


class Origin(BaseHTTPRequestHandler):
    def do_GET(self):
        content = (json.dumps(dict(success=True, ip='8.8.8.8', country_code='IN', region='Delhi')).encode()
                   if self.path == '/geo' else b'<h1>Local login fixture</h1>')
        self.send_response(200)
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *_):
        pass


class Socks4(socketserver.BaseRequestHandler):
    def read_exact(self, count):
        result = b''
        while len(result) < count:
            chunk = self.request.recv(count-len(result))
            if not chunk:
                raise ConnectionError('Closed handshake')
            result += chunk
        return result

    def handle(self):
        self.request.settimeout(10)
        upstream = None
        try:
            version, command, port, address = struct.unpack('!BBH4s', self.read_exact(8))
            for _ in range(256):
                if self.read_exact(1) == b'\0':
                    break
            else:
                return
            if version != 4 or command != 1 or address != socket.inet_aton('127.0.0.1') or port not in getattr(self.server, 'origin_ports', (self.server.origin_port,)):
                self.request.sendall(b'\0\x5b'+b'\0'*6)
                return
            upstream = socket.create_connection(('127.0.0.1', port), timeout=5)
            self.server.hits += 1
            self.request.sendall(b'\0\x5a'+b'\0'*6)
            while True:
                readable, _, _ = select.select([self.request, upstream], [], [], 2)
                if not readable:
                    if self.server.stopping:
                        break
                    continue
                for source in readable:
                    data = source.recv(65536)
                    if not data:
                        return
                    target = upstream if source is self.request else self.request
                    target.sendall(data)
        except (OSError, ConnectionError):
            pass
        finally:
            if upstream:
                upstream.close()


class ProxyServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


async def group_snapshot(context, helper):
    inspector = await context.new_page()
    try:
        await inspector.goto(f'chrome-extension://{helper.extension_id}/prepare.html')
        return await inspector.evaluate('''async () => {
            const groups = await chrome.tabGroups.query({});
            return await Promise.all(groups.map(async g => ({
                id:g.id, title:g.title, count:(await chrome.tabs.query({groupId:g.id})).length
            })));
        }''')
    finally:
        await inspector.close()


async def main():
    results = []
    origin = ThreadingHTTPServer(('127.0.0.1', 0), Origin)
    servers = [origin]
    proxies = []
    for _ in range(2):
        server = ProxyServer(('127.0.0.1', 0), Socks4)
        server.origin_port = origin.server_port
        server.hits = 0
        server.stopping = False
        servers.append(server)
        proxies.append(server)
    threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in servers]
    for thread in threads:
        thread.start()
    try:
        with tempfile.TemporaryDirectory() as directory:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(**bot._group_launch_options({'channel':'msedge','headless':True}))
                try:
                    manager = bot.IPManager(Path(directory)/'proxy.json', Mock())
                    for entry in manager.config['proxy_pool']:
                        entry['enabled'] = False
                    for entry, server in zip(manager.config['proxy_pool'], proxies):
                        entry.update(endpoint=f'socks4://127.0.0.1:{server.server_address[1]}', enabled=True)
                    manager.CHECK_URL = f'http://127.0.0.1:{origin.server_port}/geo'
                    manager.SITE_CHECK_URL = f'http://127.0.0.1:{origin.server_port}/login'
                    original_options = manager.proxy_options
                    manager.proxy_options = lambda entry: dict(original_options(entry), bypass='<-loopback>')
                    manager.set_mode('Multiple')
                    grouped = await manager.grouped_context(browser)
                    pages = await asyncio.gather(*(grouped.new_page() for _ in range(6)))
                    assert len(grouped.contexts) == 2
                    assert [page._mindspark_group_label for page in pages] == ['P1']*3 + ['P2']*3
                    for page in pages:
                        await page.goto(f'http://127.0.0.1:{origin.server_port}/login')
                        assert await page.locator('h1').inner_text() == 'Local login fixture'
                    snapshots = [await group_snapshot(c, grouped.groups) for c in grouped.contexts]
                    assert [[(g['title'],g['count']) for g in groups] for groups in snapshots] == [[('P1',3)],[('P2',3)]]
                    assert all(proxy.hits >= 1 for proxy in proxies)
                    results.append('Six concurrent allocations become native P1/P2 groups of three; actual SOCKS4 handshakes route both contexts through local proxy fixtures.')

                    old = pages[1]
                    context, group_id = old.context, old._mindspark_group_id
                    before_hits = proxies[0].hits
                    await old.reload()
                    with patch.dict(bot.os.environ, {'LOCALAPPDATA':directory}):
                        automation = bot.Automation(Mock(), Mock())
                    automation.context = grouped
                    automation.normal_open = [{'page':old}]
                    automation.pairing_open = []
                    with patch.object(bot, '_security_snapshot_quick', return_value={'status_error':True}):
                        replacement = await automation._replace_status_error_tab_for_relog(old)
                    assert replacement.context is context
                    assert replacement._mindspark_group_id == group_id
                    assert replacement._mindspark_group_label == 'P1'
                    assert replacement._mindspark_certificate_policy is not old._mindspark_certificate_policy
                    assert old._mindspark_certificate_policy.closed
                    await replacement.goto(f'http://127.0.0.1:{origin.server_port}/relogin')
                    assert proxies[0].hits > before_hits
                    assert len(grouped.contexts) == 2
                    assert len(context.pages) == 3
                    results.append('Actual status-error recovery replaces the tab inside its original context and native group; relog/reload keep the same SOCKS4 endpoint.')

                    manager.pause_context(context, 'IN-01')
                    await replacement.close()
                    try:
                        await grouped.new_page(like=replacement)
                        raise AssertionError('Paused proxy was replaced')
                    except bot.ProxyUnavailable:
                        pass
                    assert len(grouped.contexts) == 2
                    results.append('Paused proxy recovery fails closed without moving the tab to P2 or direct networking.')

                    # Rebuild a reordered subset after all old tabs are closed.
                    # Filling the first available context would wrongly swap them.
                    context._mindspark_network_failed = False
                    automation.normal_open = [dict(username='first',page=pages[0]), dict(username='second',page=pages[4])]
                    plan = {'individuals':[{'username':'second'},{'username':'first'}], 'pairs':[]}
                    bindings = automation.recovery_proxy_pages(plan)
                    for page in list(grouped.pages):
                        await page.close()
                    restored = [await grouped.new_page(like=old_page) for old_page in bindings]
                    assert [p._mindspark_group_label for p in restored] == ['P2','P1']
                    assert restored[0].context is pages[4].context
                    assert restored[1].context is pages[0].context
                    results.append('Whole-batch outage snapshot preserves original proxies for a reordered subset after every original tab is closed.')

                    direct_manager = bot.IPManager(Path(directory)/'direct.json', Mock())
                    direct = await direct_manager.grouped_context(browser)
                    direct_pages = [await direct.new_page() for _ in range(4)]
                    assert all(p._mindspark_group_label=='P0' for p in direct_pages)
                    snapshot = [await group_snapshot(c,direct.groups) for c in direct.contexts]
                    assert sorted(g['count'] for groups in snapshot for g in groups)==[1,3]
                    assert all(g['title']=='P0' for groups in snapshot for g in groups)
                    results.append('Direct mode creates P0 groups capped at three tabs, including a partial final group.')
                    browser_version = browser.version
                finally:
                    await browser.close()
    finally:
        for server in proxies:
            server.stopping = True
        for server in servers:
            server.shutdown()
            server.server_close()
        for thread in threads:
            thread.join(timeout=3)
    report = {'browser':'Microsoft Edge', 'version':browser_version, 'passed':results,
              'scope':'Loopback-only fixtures; synthetic India geolocation; no student logins or external proxy traffic.'}
    (ROOT/'test-output/proxy-groups-integration.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__ == '__main__':
    asyncio.run(main())
