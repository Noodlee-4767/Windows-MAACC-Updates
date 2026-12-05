"""Reproduce a valid location endpoint followed by an untrusted target certificate.

The checked-in private key belongs only to this public localhost test fixture.
It must never be used by a deployed server or added to a trust store.
"""
import asyncio
import json
from pathlib import Path
import ssl
import tempfile
import threading
from http.server import ThreadingHTTPServer
from unittest.mock import Mock, patch
from playwright.async_api import Error as PlaywrightError

from proxy_groups_integration import bot, ROOT, Origin, ProxyServer, Socks4


async def main():
    geo = ThreadingHTTPServer(('127.0.0.1', 0), Origin)
    target = ThreadingHTTPServer(('127.0.0.1', 0), Origin)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(ROOT/'tests/fixtures/tls/localhost.crt', ROOT/'tests/fixtures/tls/localhost.key')
    target.socket = tls.wrap_socket(target.socket, server_side=True)
    proxy = ProxyServer(('127.0.0.1',0), Socks4)
    proxy.origin_port = geo.server_port
    proxy.origin_ports = (geo.server_port, target.server_port)
    proxy.hits, proxy.stopping = 0, False
    servers = [geo,target,proxy]
    threads = [threading.Thread(target=s.serve_forever,daemon=True) for s in servers]
    for thread in threads:thread.start()
    try:
        with tempfile.TemporaryDirectory() as directory:
            async with bot.async_playwright() as runtime:
                browser = await runtime.chromium.launch(headless=True,channel='msedge')
                try:
                    manager=bot.IPManager(Path(directory)/'proxy.json',Mock())
                    for entry in manager.config['proxy_pool']:entry['enabled']=False
                    entry=manager.config['proxy_pool'][0]
                    entry.update(endpoint=f'socks4://127.0.0.1:{proxy.server_address[1]}',enabled=True)
                    manager.set_mode('Multiple')
                    manager.CHECK_URL=f'http://127.0.0.1:{geo.server_port}/geo'
                    manager.SITE_CHECK_URL=f'https://127.0.0.1:{target.server_port}/login'
                    original=manager.proxy_options
                    manager.proxy_options=lambda entry:dict(original(entry),bypass='<-loopback>')
                    try:
                        await manager.new_context(browser)
                        raise AssertionError('Invalid target certificate was accepted')
                    except bot.ProxyCertificateError:
                        pass
                    assert entry['verification_status']=='CERTIFICATE_ERROR'
                    assert entry['target_status']=='CERTIFICATE_ERROR'
                    assert manager._cursor==0
                    assert not browser.contexts
                    assert proxy.hits>=2
                    report={'passed':['India location success does not override an invalid target TLS certificate.',
                                      'Real Edge and SOCKS4 reject the untrusted localhost target, close the failed context, and retain the proxy cursor.'],
                            'scope':'Loopback-only TLS fixture; no trusted certificates installed; no student data.'}
                    # Substitute only the allowed origin for this loopback test.
                    # Production retains the exact learn.mindspark.in:443 constant.
                    with patch.object(bot.MindsparkCertificateBypass, 'ALLOWED_ORIGIN', ('https','127.0.0.1',target.server_port)):
                        context = await manager.new_context(browser)
                        assert entry['target_status'] == 'CERTIFICATE_BYPASSED'
                        assert manager._cursor == 1
                        endpoint = context._mindspark_proxy_endpoint
                        page = await context.new_page()
                        policy = await manager.configure_page_security(page)
                        assert await manager.configure_page_security(page) is policy
                        assert (await page.goto(manager.SITE_CHECK_URL)).status == 200
                        assert (await page.reload()).status == 200
                        assert context._mindspark_proxy_endpoint == endpoint
                        report['passed'].append('Allowed target loads and reloads automatically through its original SOCKS4 proxy.')
                        # While the exception is active, an untrusted location
                        # endpoint must still fail in a separate probe page.
                        original_check = manager.CHECK_URL
                        manager.CHECK_URL = f'https://127.0.0.1:{target.server_port}/geo'
                        try:
                            await manager.validate_context(context,entry)
                            raise AssertionError('IP check inherited the site certificate exception')
                        except bot.ProxyCertificateError:
                            assert entry['target_status'] == 'NOT_CHECKED'
                        manager.CHECK_URL = original_check
                        report['passed'].append('IP verification keeps TLS validation while an allowed workflow page is open.')
                        try:
                            await page.goto(f'https://localhost:{target.server_port}/login')
                            raise AssertionError('Unrelated origin inherited the certificate exception')
                        except PlaywrightError:
                            pass
                        assert policy.blocked and context._mindspark_network_failed
                        assert context._mindspark_proxy_endpoint == endpoint
                        report['passed'].append('A different origin is blocked and the same proxy context is paused.')
                        await context.close()
                        manager.config['mindspark_certificate_bypass'] = False
                        try:
                            await manager.new_context(browser)
                            raise AssertionError('Disabled bypass accepted the untrusted target')
                        except bot.ProxyCertificateError:
                            pass
                        assert manager._cursor == 1 and not browser.contexts
                        report['passed'].append('Disabling the setting restores strict target validation without rotating proxies.')
                finally:await browser.close()
    finally:
        proxy.stopping=True
        for server in servers:server.shutdown();server.server_close()
        for thread in threads:thread.join(timeout=3)
    (ROOT/'test-output/certificate-integration.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__':asyncio.run(main())
