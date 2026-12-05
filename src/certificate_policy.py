"""User-requested certificate exception for one exact HTTPS origin only."""


class MindsparkCertificateBypass:
    ALLOWED_ORIGIN = ('https', 'learn.mindspark.in', 443)

    @classmethod
    def permits(cls, url):
        try:
            parsed = urlsplit(url)
            return (parsed.username is None and parsed.password is None
                    and (parsed.scheme, parsed.hostname, parsed.port if parsed.port is not None else 443) == cls.ALLOWED_ORIGIN)
        except (TypeError, ValueError, AttributeError):
            return False

    def __init__(self, page, session, log):
        self.page = weakref.ref(page)
        self.session, self.log = session, log
        self.used = self.blocked = self.closed = False

    @classmethod
    async def attach(cls, page, log, session=None):
        existing = getattr(page, '_mindspark_certificate_policy', None)
        if existing is not None:
            return existing
        session = session or await page.context.new_cdp_session(page)
        policy = cls(page, session, log)
        session.on('Security.certificateError', policy._handle)
        try:
            await session.send('Security.enable')
            await session.send('Security.setOverrideCertificateErrors', {'override': True})
        except BaseException:
            session.remove_listener('Security.certificateError', policy._handle)
            await session.detach()
            raise
        page._mindspark_certificate_policy = policy
        page.once('close', policy._close)
        return policy

    def _close(self, *_):
        self.closed = True
        self.session.remove_listener('Security.certificateError', self._handle)

    async def _handle(self, event):
        if self.closed:
            return
        allowed = self.permits(event.get('requestURL'))
        page = self.page()
        if not allowed:
            self.blocked = True
            if page is not None:
                page.context._mindspark_network_failed = True
                page.context._mindspark_network_failure_reason = 'certificate'
        try:
            await self.session.send('Security.handleCertificateError', {
                'eventId': event['eventId'], 'action': 'continue' if allowed else 'cancel'
            })
            if allowed and not self.used:
                self.used = True
                self.log('Mindspark certificate warning bypassed automatically for learn.mindspark.in; proxy unchanged.')
            elif not allowed:
                self.log('Certificate error outside the Mindspark exception remains blocked; proxy unchanged.')
        except Exception as error:
            # Closing/navigating a page can invalidate a queued certificate event.
            # Never broaden the exception or disable TLS checks as a fallback.
            message = str(error)
            if not self.closed and 'Unknown event id' not in message and 'closed' not in message.lower():
                self.log('Certificate decision could not be applied; no global certificate bypass was enabled.')
