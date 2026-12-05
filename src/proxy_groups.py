"""Native, event-driven tab groups in the bot's temporary Chromium profiles."""


def _group_launch_options(options):
    options = dict(options)
    options['args'] = list(options.get('args', [])) + ['--enable-unsafe-extension-debugging']
    options['ignore_default_args'] = ['--disable-extensions']
    return options


class NativeProxyGroups:
    # No host access, content scripts, background worker, timers, or network code.
    MANIFEST = {'manifest_version': 3, 'name': 'MindSpark Proxy Tab Groups',
                'version': '1.0', 'permissions': ['tabGroups'], 'incognito': 'split'}
    GROUP_SCRIPT = r'''async ({label, preferred}) => {
        const tab = await chrome.tabs.getCurrent();
        const groups = await chrome.tabGroups.query({windowId: tab.windowId, title: label});
        groups.sort((a, b) => (b.id === preferred) - (a.id === preferred));
        let groupId;
        for (const group of groups) {
            const members = await chrome.tabs.query({groupId: group.id});
            if (members.length < 3) { groupId = group.id; break; }
        }
        const options = {tabIds: [tab.id]};
        if (groupId !== undefined) options.groupId = groupId;
        groupId = await chrome.tabs.group(options);
        const colors = ['grey', 'blue', 'green', 'orange', 'purple', 'cyan'];
        await chrome.tabGroups.update(groupId, {
            title: label, color: colors[Number(label.slice(1)) % colors.length], collapsed: false
        });
        return {groupId, tabId: tab.id};
    }'''

    def __init__(self, browser, directory):
        self._browser = weakref.ref(browser)
        self.directory = Path(directory)
        self.extension_id = None

    @property
    def browser(self):
        browser = self._browser()
        if browser is None:
            raise RuntimeError('The original browser was closed')
        return browser

    async def install(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        for name, content in (
            ('manifest.json', json.dumps(self.MANIFEST, indent=2)),
            ('prepare.html', '<!doctype html><meta charset="utf-8"><title>Preparing proxy group</title>'),
        ):
            path = self.directory / name
            if not path.exists() or path.read_text(encoding='utf-8') != content:
                path.write_text(content, encoding='utf-8')
        session = admin = None
        try:
            session = await self.browser.new_browser_cdp_session()
            loaded = await session.send('Extensions.loadUnpacked', {'path': str(self.directory.resolve())})
            self.extension_id = loaded['id']
            admin = await self.browser.new_context()
            page = await admin.new_page()
            await page.goto('chrome://extensions/', wait_until='domcontentloaded', timeout=10000)
            await page.evaluate('''id => chrome.developerPrivate.updateExtensionConfiguration({
                extensionId: id, incognitoAccess: true
            })''', self.extension_id)
        except Exception as error:
            raise RuntimeError('Native P0/P1 tab groups require a current Chromium-based browser. '
                               'Update Edge/Chrome and retry. No ungrouped workflow was started.') from error
        finally:
            if admin is not None:
                await admin.close()
            if session is not None:
                await session.detach()

    async def assign(self, page, label, preferred=None):
        await page.goto(f'chrome-extension://{self.extension_id}/prepare.html',
                        wait_until='domcontentloaded', timeout=10000)
        result = await page.evaluate(self.GROUP_SCRIPT, {'label': label, 'preferred': preferred})
        page._mindspark_group_id = result['groupId']
        page._mindspark_group_label = label
        page._mindspark_proxy_id = getattr(page.context, '_mindspark_proxy_id', None)
        await page.goto('about:blank', wait_until='domcontentloaded', timeout=10000)


class GroupedBrowserContext:
    """At most three bot tabs per real context; replacements retain that context.

    Contexts share the existing browser process. Closing/relogging a page never
    calls the pool allocator, rotates the endpoint, or copies account cookies.
    """
    def __init__(self, manager, browser, groups, options):
        self.manager, self.browser, self.groups = manager, browser, groups
        self.options = options
        self.contexts = []
        self._listeners = []
        self._lock = asyncio.Lock()
        self._layout = None

    @property
    def pages(self):
        return [page for context in self.contexts for page in context.pages]

    @property
    def request(self):
        if not self.contexts:
            raise RuntimeError('Open a tab before making context requests')
        return self.contexts[0].request

    def on(self, event, listener):
        self._listeners.append((event, listener))
        for context in self.contexts:
            context.on(event, listener)

    def register_layout(self, index, total):
        self._layout = (index, total)
        for context in self.contexts:
            _BROWSER_WINDOW_FOREGROUND.register_layout(context, index, total)

    async def new_page(self, like=None):
        async with self._lock:
            if not self.browser.is_connected():
                raise ProxyUnavailable('Original browser disconnected; proxy assignment cannot be replaced safely')
            if like is not None:
                context = like.context
                if context not in self.contexts:
                    raise ProxyUnavailable('Original proxy context is unavailable; no reassignment was attempted')
                if not like.is_closed():
                    raise ValueError('Close the old tab before replacing it')
            else:
                context = next((c for c in self.contexts if len(c.pages) < 3
                                and not getattr(c, '_mindspark_network_failed', False)), None)
                if context is None:
                    context = await self.manager.new_context(self.browser, **self.options)
                    for event, listener in self._listeners:
                        context.on(event, listener)
                    self.contexts.append(context)
                    if self._layout is not None:
                        _BROWSER_WINDOW_FOREGROUND.register_layout(context, *self._layout)
            if getattr(context, '_mindspark_network_failed', False):
                raise ProxyUnavailable('The original proxy is paused; retry it explicitly before recovery')
            if len(context.pages) >= 3:
                raise ProxyUnavailable('Three-tab proxy group is full; no proxy reassignment was attempted')
            page = await context.new_page()
            try:
                await self.groups.assign(page, context._mindspark_group_label,
                                         getattr(like, '_mindspark_group_id', None))
                await self.manager.configure_page_security(page)
            except BaseException:
                await page.close()
                raise
            return page

    async def close(self):
        for context in reversed(self.contexts):
            await context.close()
        self.contexts.clear()
