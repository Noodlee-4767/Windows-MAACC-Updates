"""Real Edge/Playwright with local DOM fixtures and a local fake HTTP proxy."""
import asyncio
import json
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from test_release import bot, ROOT


class ProxyFixture(BaseHTTPRequestHandler):
    hits = []
    def log_message(self, *args): pass
    def do_GET(self):
        self.hits.append(self.path)
        data = (json.dumps(dict(success=True, country_code='IN', ip='8.8.8.8', region='Punjab'))
                if 'proxy-check.invalid' in self.path else '<h1>LOCAL PROXY FIXTURE</h1>')
        self.send_response(200); self.send_header('Content-Type', 'text/html')
        self.end_headers(); self.wfile.write(data.encode())


async def main():
    results = []
    with tempfile.TemporaryDirectory() as directory:
        with patch.dict(bot.os.environ, {'LOCALAPPDATA': directory}):
            a = bot.Automation(Mock(), Mock())
        async with bot.async_playwright() as runtime:
            browser = await runtime.chromium.launch(headless=True, channel='msedge')
            context = await browser.new_context()
            a.context = context
            context.on('page', a._watch_locked_page)
            with patch.object(bot._BROWSER_WINDOW_FOREGROUND, 'activate', new=AsyncMock()):
                page = await context.new_page()
                # Subject initializer changes the DOM exactly as the legacy selectors expect.
                await page.set_content('<div id="learnCurveCard">Learn</div><script>\n                document.querySelector(\'#learnCurveCard\').onclick=()=>{\n                document.body.innerHTML=\'<button>आगे</button>\';\n                document.querySelector(\'button\').onclick=()=>document.body.innerHTML=\'<input class="number_text">\';};\n                </script>')
                a.normal_open = [{'page': page, 'username': 'fixture'}]
                assert (await a.hindi_start_all())[2] == 0
                assert a.recovery.record(page)['state'] == 'INITIALIZATION_VERIFIED'
                with patch.object(a, '_fast_start_state', new=AsyncMock(side_effect=AssertionError('verified tab scanned again'))):
                    assert (await a.hindi_start_all())[2] == 0
                results.append('Hindi initialization and verified-tab skip')
                # A relog invalidates only its own tab; unrelated close buttons survive.
                a.recovery.invalidate(page)
                await page.set_content('''<span class=profileName>A</span><span class=profileName>B</span>
                    <button id=unrelated onclick="this.remove()">X</button>
                    <div id=secondary_user_popup><div class=addFriendContainer>
                    <button id=closePopup onclick="document.querySelector('#secondary_user_popup').remove()">X</button>
                    </div></div><input class=number_text>''')
                a.normal_open = []; a.pairing_open = [{'page':page, 'pair':{'s1':{'username':'fixture'},'s2':{'username':'fixture2'}}}]
                assert await a.recovery.run('Hindi') == 0
                assert await page.locator('#unrelated').count() == 1
                assert await page.locator('#secondary_user_popup').count() == 0
                results.append('Scoped Friend Login popup; unrelated X untouched')
                a.recovery.new_cycle(); a.pairing_open=[];a.normal_open=[{'page':page,'username':'fixture'}]
                # Keep real selectors/actions, provide three simple topic cards via JS.
                await page.set_content('''<div id="topicsCurveCard">विषय</div><script>
                    document.querySelector('#topicsCurveCard').onclick=()=>{
                      document.body.innerHTML=[1,2,3].map(i=>`<mat-card id="activeTopicCard${i}" style="display:block;width:150px;height:50px">Topic ${i}</mat-card>`).join('');
                      document.querySelectorAll('mat-card').forEach(el=>el.onclick=()=>{
                        document.body.innerHTML='<button>आगे</button>';
                        document.querySelector('button').onclick=()=>document.body.innerHTML='<input class="number_text">';
                      });
                    };</script>''')
                # Legacy topic discovery requires production card structure; test its
                # selector adapter while keeping browser clicks and state checks real.
                async def cards(p): return await p.locator('mat-card').all()
                with patch.object(a, '_visible_math_topic_cards', new=cards):
                    assert (await a.math_start_all())[2] == 0
                results.append('Math initialization with real topic/progression clicks')
                await page.close()
                assert not a.normal_open and not a.recovery.records
                results.append('Closed-page cleanup')
            server = ThreadingHTTPServer(('127.0.0.1', 0), ProxyFixture)
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            manager = bot.IPManager(Path(directory)/'proxy.json', Mock())
            manager.CHECK_URL = 'http://proxy-check.invalid/'  # local fake proxy only
            manager.SITE_CHECK_URL = 'http://fixture.invalid/'
            entry = manager.config['proxy_pool'][0]
            entry.update(endpoint=f'http://127.0.0.1:{server.server_port}', enabled=True)
            manager.set_mode('Multiple')
            proxied = await manager.new_context(browser)
            proxy_page = await proxied.new_page()
            await proxy_page.goto('http://fixture.invalid/')
            assert await proxy_page.locator('h1').inner_text() == 'LOCAL PROXY FIXTURE'
            direct = await browser.new_context()
            direct_page = await direct.new_page(); await direct_page.set_content('<h1>DIRECT</h1>')
            await direct_page.bring_to_front(); await proxy_page.bring_to_front()
            await proxy_page.reload()
            assert sum('fixture.invalid' in hit for hit in ProxyFixture.hits) >= 2
            results.append('Direct/proxied contexts coexist; tab switch retains proxy')
            server.shutdown();server.server_close();thread.join(timeout=2)
            try: await proxy_page.goto('http://unavailable.invalid/', timeout=1500)
            except Exception: pass
            await asyncio.sleep(.1)
            assert proxied._mindspark_network_failed
            results.append('Proxy failure pauses context; no direct retry')
            await browser.close()
    out = ROOT/'test-output';out.mkdir(exist_ok=True)
    (out/'browser-integration.json').write_text(json.dumps({'passed':results,'proxy_geolocation':'Synthetic fixture; no real endpoint verified'},indent=2))
    print(json.dumps({'passed': results}, indent=2))


if __name__ == '__main__': asyncio.run(main())
