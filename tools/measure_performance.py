"""Isolated GUI + six local Edge tabs; no accounts, enrollment or updates."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import Mock
import winreg
import psutil

ROOT = Path(__file__).resolve().parents[1]


async def measure(version):
    path = ROOT / ('baseline/platforms/windows/mindspark_bot.py' if version == '1.2.6' else 'release/mindspark_bot.py')
    spec = importlib.util.spec_from_file_location('measured_bot', path)
    bot = importlib.util.module_from_spec(spec); spec.loader.exec_module(bot)
    with tempfile.TemporaryDirectory() as directory:
        os.environ['LOCALAPPDATA'] = directory
        bot._get_app_base_dir = lambda: directory
        bot.SupportReporter._retry_loop = lambda self: None
        bot._remote_module.RemoteWorker = lambda *args: SimpleNamespace(ready=__import__('threading').Event())
        bot.App._begin_startup_browser_setup = lambda self: None
        bot.App._check_cloud_version_status = lambda self: None
        root = bot.tk.Tk()
        app = bot.App(root)
        root.withdraw()
        root.update()
        app_errors = []
        root.report_callback_exception = lambda *args: app_errors.append(str(args[1]))
        root_calls = 0
        original_after = root.after
        def after(*args, **kwargs):
            nonlocal root_calls
            root_calls += 1
            return original_after(*args, **kwargs)
        root.after = after
        latencies = []
        def tick(planned):
            latencies.append(max(0, time.perf_counter() - planned) * 1000)
            root.after(50, tick, time.perf_counter() + .05)
        root.after(50, tick, time.perf_counter() + .05)
        process = psutil.Process()
        def sample():
            processes = [process] + process.children(recursive=True)
            rows = []
            for p in processes:
                try:
                    cpu = p.cpu_times()
                    rows.append((p.pid, p.memory_info().rss, cpu.user + cpu.system, p.num_threads()))
                except psutil.Error: pass
            return rows
        async def phase(seconds, active=False, pages=None):
            nonlocal root_calls
            latency_start = len(latencies); calls_start = root_calls
            before = sample(); began = time.perf_counter(); snapshots = []
            next_work = began; next_sample = began; counter = 0
            while time.perf_counter() - began < seconds:
                root.update()
                if active and time.perf_counter() >= next_work:
                    counter += 1
                    for index in range(10): app.log_detail({'event':'CONTROLLED_TEST', 'sequence':counter, 'index':index})
                    app.btn_full_auto._hover(counter % 2 == 0)
                    if pages:
                        await pages[counter % len(pages)].evaluate('document.querySelector("#count").textContent = Number(document.querySelector("#count").textContent) + 1')
                    next_work = time.perf_counter() + .1
                if time.perf_counter() >= next_sample:
                    snapshots.append(sample())
                    next_sample = time.perf_counter() + .5
                await asyncio.sleep(.005)
            elapsed = time.perf_counter() - began
            after_rows = sample()
            cpu_before = {p:c for p, _, c, _ in before}
            cpu_seconds = sum(max(0, c-cpu_before.get(p, c)) for p, _, c, _ in after_rows)
            memory = [sum(row[1] for row in snap)/1024**2 for snap in snapshots]
            delays = latencies[latency_start:]
            return dict(seconds=round(elapsed,2), rss_mib_mean=round(statistics.mean(memory),2),
                cpu_seconds=round(cpu_seconds,3), cpu_percent_one_core=round(cpu_seconds/elapsed*100,2),
                processes=len(after_rows), threads=sum(row[3] for row in after_rows),
                gui_p95_delay_ms=round(sorted(delays)[min(len(delays)-1,int(len(delays)*.95))],2),
                scheduled_root_callbacks=root_calls-calls_start)
        idle = await phase(5)
        async with bot.async_playwright() as runtime:
            browser = await runtime.chromium.launch(headless=True, channel='msedge')
            context = await browser.new_context()
            pages = []
            for _ in range(6):
                page = await context.new_page()
                await page.set_content('<h1>Controlled workload</h1><span id="count">0</span>')
                pages.append(page)
            browser_idle = await phase(5)
            active = await phase(8, active=True, pages=pages)
            browser_version = browser.version
            await browser.close()
        # GUI smoke checks share the exact instantiated application.
        app.btn_full_auto._hover(True); app.btn_full_auto._hover(False)
        if version == '1.2.7':
            assert tuple(app.ip_mode_box['values']) == ('Same', 'Multiple')
            assert not hasattr(app, '_open_theme_picker')
            app._open_settings();root.update();app._settings_dialog.destroy();root.update()
            app._open_proxy_settings();root.update()
            for modal in list(app._modal_stack):
                try: modal.destroy()
                except Exception: pass
        root.update()
        app.loop.call_soon_threadsafe(app.loop.stop)
        root.destroy()
        if app_errors: raise AssertionError(app_errors)
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'HARDWARE\DESCRIPTION\System\CentralProcessor\0') as key:
            cpu_name = winreg.QueryValueEx(key, 'ProcessorNameString')[0]
        result = dict(version=version, platform=platform.platform(), cpu=cpu_name,
            ram_gib=round(psutil.virtual_memory().total/1024**3,2), python=platform.python_version(),
            browser=browser_version, idle_gui=idle, six_tabs_idle=browser_idle, active=active,
            caveat='Hidden Tk GUI; headless Edge; six local synthetic pages; network/background enrollment and updates disabled equally. Sum of RSS includes browser subprocesses and may double count shared pages. Not a live Mindspark benchmark.')
        output = ROOT/'test-output';output.mkdir(exist_ok=True)
        suffix = '-' + sys.argv[2] if len(sys.argv) > 2 else ''
        (output/f'performance-{version}{suffix}.json').write_text(json.dumps(result,indent=2))
        print(json.dumps(result,indent=2))


if __name__ == '__main__': asyncio.run(measure(sys.argv[1]))
