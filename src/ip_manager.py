"""Regional proxy configuration. Bundled into the updater's single entrypoint."""
import ipaddress
import weakref
from pathlib import Path

BUNDLED_PROXY_POOL = []  # Filled from src/proxy_pool.json by the release builder.
PROXY_POOL_REVISION = '20261125-india-15'

class ProxyUnavailable(RuntimeError):
    pass


class ProxyCertificateError(ProxyUnavailable):
    pass


def _proxy_secret(value, decrypt=False):
    """Windows DPAPI, current user scope; never persist plaintext credentials."""
    import ctypes
    from ctypes import wintypes
    if os.name != 'nt':
        raise ValueError('Proxy credential storage requires Windows DPAPI')
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    raw = base64.b64decode(value, validate=True) if decrypt else value.encode('utf-8')
    buf = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    output = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise ValueError('Windows could not access the stored proxy credentials')
    try:
        result = ctypes.string_at(output.data, output.size)
        return result.decode('utf-8') if decrypt else base64.b64encode(result).decode('ascii')
    finally:
        kernel.LocalFree(output.data)


class IPManager:
    REGIONS = ('Himachal Pradesh', 'Chandigarh', 'Punjab', 'Haryana',
               'Delhi', 'Delhi NCR', 'Uttarakhand')
    CHECK_URL = 'https://ipwho.is/'
    SITE_CHECK_URL = 'https://learn.mindspark.in/Student/onboard/login/en'

    @staticmethod
    def template():
        return {'mode': 'Same', 'bundled_pool_revision': PROXY_POOL_REVISION,
                'mindspark_certificate_bypass': True,
                'proxy_pool': json.loads(json.dumps(BUNDLED_PROXY_POOL))}

    def __init__(self, path, log):
        self.path, self.log = Path(path), log
        self.config = self.template()
        self.error = None
        self._contexts = weakref.WeakKeyDictionary()
        self._cursor = 0
        self._group_helpers = weakref.WeakKeyDictionary()
        try:
            if self.path.exists():
                value = json.loads(self.path.read_text(encoding='utf-8'))
                self.validate_config(value)
                self.config = value
                if value.get('bundled_pool_revision') != PROXY_POOL_REVISION:
                    defaults = {entry['id']: entry for entry in self.template()['proxy_pool']}
                    for entry in value['proxy_pool']:
                        if not entry.get('endpoint') and not entry.get('credential_dpapi'):
                            entry.update(defaults[entry['id']])
                    value['bundled_pool_revision'] = PROXY_POOL_REVISION
                    self.save()
        except (OSError, ValueError, TypeError) as error:
            self.error = 'Proxy configuration is invalid. Repair it in Settings before using Multiple.'

    @property
    def mode(self):
        return self.config['mode']

    @classmethod
    def validate_config(cls, value):
        if not isinstance(value, dict) or value.get('mode', 'Same') not in ('Same', 'Multiple'):
            raise ValueError('I.P must be Same or Multiple')
        pool = value.get('proxy_pool')
        if not isinstance(pool, list) or len(pool) != 15:
            raise ValueError('Proxy configuration requires exactly 15 slots')
        if {e.get('id') for e in pool if isinstance(e, dict)} != {f'IN-{i:02}' for i in range(1, 16)}:
            raise ValueError('Proxy slot identifiers must be IN-01 through IN-15')
        for entry in pool:
            if not isinstance(entry.get('enabled', False), bool):
                raise ValueError('Proxy enabled must be true or false')
            if entry.get('enabled') and not entry.get('endpoint'):
                raise ValueError('Enabled proxy slots require endpoints')
            if entry.get('endpoint') is not None:
                cls.proxy_options(entry, credentials=False)
            if any(key in entry for key in ('password', 'username')):
                raise ValueError('Use the credential fields in Settings; plaintext credentials are not allowed')
        value.setdefault('mode', 'Same')
        if not isinstance(value.setdefault('mindspark_certificate_bypass', True), bool):
            raise ValueError('Mindspark certificate bypass must be true or false')

    @staticmethod
    def proxy_options(entry, credentials=True):
        endpoint = entry.get('endpoint')
        try:
            parsed = urlsplit(endpoint or '')
            if (parsed.scheme not in ('http', 'https', 'socks4', 'socks5') or not parsed.hostname
                    or not parsed.port or parsed.username is not None or parsed.password is not None
                    or parsed.path not in ('', '/') or parsed.query or parsed.fragment
                    or any(c.isspace() for c in endpoint)):
                raise ValueError()
            if entry.get('expected_country', 'IN') != 'IN':
                raise ValueError()
        except (ValueError, TypeError, AttributeError):
            raise ValueError('Use protocol://host:port without embedded credentials; expected country must be IN') from None
        result = {'server': endpoint.rstrip('/')}
        secret = entry.get('credential_dpapi')
        if secret and parsed.scheme in ('socks4', 'socks5'):
            raise ValueError('SOCKS credentials are unsupported; use HTTP(S) or unauthenticated SOCKS4/SOCKS5')
        if secret and credentials:
            try:
                auth = json.loads(_proxy_secret(secret, decrypt=True))
                result.update(username=auth['username'], password=auth['password'])
            except Exception:
                raise ValueError('Cannot unlock proxy credentials for this Windows user; re-enter them in Settings') from None
        return result

    def save(self):
        self.validate_config(self.config)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            temporary.write_text(json.dumps(self.config, indent=2), encoding='utf-8')
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def configured(self):
        pool = [e for e in self.config['proxy_pool'] if e.get('enabled') and e.get('endpoint')]
        return sorted(pool, key=lambda e: self.REGIONS.index(e.get('expected_region'))
                      if e.get('expected_region') in self.REGIONS else len(self.REGIONS))

    def set_mode(self, mode):
        if mode not in ('Same', 'Multiple'):
            raise ValueError('I.P must be Same or Multiple')
        if mode == 'Multiple' and (self.error or not self.configured()):
            raise ValueError(self.error or 'Configure and enable an authorized proxy in Settings first')
        old = self.config['mode']
        self.config['mode'] = mode
        try:
            self.save()
            self.error = None
        except Exception:
            self.config['mode'] = old
            raise

    async def validate_context(self, context, entry):
        page = None
        session = None
        certificate_policy = None
        phase = 'IP check'
        try:
            async def check():
                nonlocal page, session, phase, certificate_policy
                page = await context.new_page()
                response = await page.goto(self.CHECK_URL, wait_until='domcontentloaded', timeout=12000)
                if response is None or response.status != 200:
                    raise ValueError('Connectivity check failed')
                body = await page.locator('body').inner_text(timeout=2000)
                if len(body) > 32000:
                    raise ValueError('Invalid IP verification response')
                data = json.loads(body)
                if data.get('success') is not True or not ipaddress.ip_address(data.get('ip', '')).is_global:
                    raise ValueError('No verified public IP')
                if data.get('country_code') != 'IN':
                    raise ValueError('Reported country is not India')
                phase = 'Mindspark check'
                # A location-service success does not establish that the proxy
                # can securely reach Mindspark. Do not execute login-page scripts
                # while probing, especially when retrying a live context.
                session = await context.new_cdp_session(page)
                await session.send('Emulation.setScriptExecutionDisabled', {'value': True})
                certificate_policy = await self.configure_page_security(page, session=session)
                site = await page.goto(self.SITE_CHECK_URL, wait_until='domcontentloaded', timeout=12000)
                expected, actual = urlsplit(self.SITE_CHECK_URL), urlsplit(page.url)
                if (site is None or site.status != 200 or actual.hostname != expected.hostname
                        or actual.scheme != expected.scheme):
                    raise ValueError('Mindspark did not return a valid login response')
                bypassed = certificate_policy is not None and certificate_policy.used
                entry.update(verification_status='VERIFIED', reported_ip=data['ip'],
                             reported_country='IN', reported_region=str(data.get('region', ''))[:120],
                             last_success=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                             target_status='CERTIFICATE_BYPASSED' if bypassed else 'VERIFIED', last_error=None)
                self.save()
                self.log(f"Proxy {entry['id']} verified in India; Mindspark " +
                         ('loaded with the requested certificate exception.' if bypassed else 'certificate verified.'))
            await asyncio.wait_for(check(), timeout=30)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            certificate_failure = ('ERR_CERT_' in str(error) or 'CERTIFICATE_VERIFY_FAILED' in str(error)
                                   or (certificate_policy is not None and certificate_policy.blocked))
            status = 'CERTIFICATE_ERROR' if certificate_failure else 'FAILED'
            entry['verification_status'] = status
            entry['target_status'] = status if phase == 'Mindspark check' else 'NOT_CHECKED'
            entry['last_error'] = (f'{phase}: untrusted HTTPS certificate' if certificate_failure
                                   else f'{phase}: connection or response verification failed')
            try:
                self.save()
            except OSError:
                pass
            self.log(f"Proxy {entry['id']}: {entry['last_error']}. No workflow tabs were opened by this validation.")
            exception = ProxyCertificateError if certificate_failure else ProxyUnavailable
            raise exception(f"Proxy {entry['id']}: {entry['last_error']}; no direct fallback") from None
        finally:
            if session is not None:
                try:
                    await session.detach()
                except Exception:
                    pass
            if page is not None:
                try:
                    await asyncio.wait_for(page.close(), timeout=2)
                except Exception:
                    self.log('Proxy verification page cleanup failed; the context will remain paused or close.')

    async def configure_page_security(self, page, session=None):
        if self.config.get('mindspark_certificate_bypass', True):
            return await MindsparkCertificateBypass.attach(page, self.log, session=session)
        return None

    async def new_context(self, browser, **kwargs):
        if self.error:
            raise ProxyUnavailable(self.error)
        if self.mode == 'Same':
            context = await browser.new_context(**kwargs)
            context._mindspark_proxy_id = None
            context._mindspark_group_label = 'P0'
            return context
        if self.error or not self.configured():
            raise ProxyUnavailable(self.error or 'No enabled authorized proxy is configured')
        pool = self.configured()
        entry = pool[self._cursor % len(pool)]
        context = await browser.new_context(proxy=self.proxy_options(entry), **kwargs)
        context._mindspark_proxy_id = entry['id']
        context._mindspark_group_label = 'P' + str(int(entry['id'].split('-')[1]))
        context._mindspark_proxy_endpoint = entry['endpoint']
        try:
            await self.validate_context(context, entry)
        except BaseException:
            await context.close()
            raise
        self._cursor += 1
        self._contexts[context] = entry['id']
        context._mindspark_network_failed = False
        def failed(request):
            if request.is_navigation_request() and request.frame == request.frame.page.main_frame:
                reason = str(request.failure or '')
                if 'ABORTED' not in reason:
                    self.pause_context(context, entry['id'], 'certificate' if 'ERR_CERT_' in reason else None)
        def rejected(response):
            request = response.request
            if response.status in (403, 407, 429) and request.is_navigation_request():
                self.pause_context(context, entry['id'])
        context.on('requestfailed', failed)
        context.on('response', rejected)
        return context

    async def grouped_context(self, browser, **kwargs):
        helper = self._group_helpers.get(browser)
        if helper is None:
            helper = NativeProxyGroups(browser, self.path.parent / 'tab-groups')
            await helper.install()
            self._group_helpers[browser] = helper
        return GroupedBrowserContext(self, browser, helper, kwargs)

    def pause_context(self, context, identity, reason=None):
        if not context._mindspark_network_failed:
            context._mindspark_network_failed = True
            context._mindspark_network_failure_reason = reason
            message = ('Mindspark HTTPS certificate verification failed' if reason == 'certificate'
                       else 'connection failed or was rejected')
            self.log(f'Proxy {identity}: {message}. Context paused; the assigned proxy is unchanged.')

    async def retry_contexts(self):
        for context, identity in list(self._contexts.items()):
            if getattr(context, '_mindspark_network_failed', False):
                entry = next(e for e in self.config['proxy_pool'] if e['id'] == identity)
                if entry['endpoint'] != context._mindspark_proxy_endpoint:
                    raise ProxyUnavailable('The assigned endpoint changed; restart rather than switching a live tab')
                await self.validate_context(context, entry)
                context._mindspark_network_failed = False

