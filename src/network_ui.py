    def _network_busy(self):
        return bool(getattr(self, '_full_auto_running', False) or getattr(self, '_network_working', False))

    def _on_ip_changed(self, _event=None):
        manager = self.automation.ip_manager
        requested = self.ip_mode_var.get()
        if self._network_busy():
            self.ip_mode_var.set(manager.mode)
            return
        if self.automation.context is not None:
            self.ip_mode_var.set(manager.mode)
            messagebox.showinfo('I.P', 'Stop and restart the bot before changing I.P. Existing browser contexts keep their original connection.')
            return
        try:
            manager.set_mode(requested)
            self.log_milestone('I.P: ' + requested)
        except Exception as error:
            self.ip_mode_var.set(manager.mode)
            messagebox.showerror('I.P configuration', str(error))

    def _open_proxy_settings(self):
        if self._network_busy():
            messagebox.showinfo('Proxy settings', 'Stop the current workflow before editing or validating proxies.')
            return
        manager = self.automation.ip_manager
        dialog = _new_dialog(self.root, bg=self.C['panel'])
        dialog.geometry('520x730')
        tk.Label(dialog, text='Indian proxy pool', bg=self.C['panel'], fg=self.C['text'], font=(GUI_FONT, 16, 'bold')).pack(pady=14)
        tk.Label(dialog, text='15 supplied proxies. HTTP, HTTPS, SOCKS4 and SOCKS5.\nMultiple: three tabs per proxy group. Same: P0 groups.', bg=self.C['panel'], fg=self.C['muted']).pack()
        form = tk.Frame(dialog, bg=self.C['panel']); form.pack(fill='x', padx=24, pady=12)
        slot = tk.StringVar(value='IN-01')
        selector = ttk.Combobox(form, textvariable=slot, values=[e['id'] for e in manager.config['proxy_pool']], state='readonly')
        selector.grid(row=0, column=1, sticky='ew')
        tk.Label(form, text='Slot', bg=self.C['panel'], fg=self.C['text']).grid(row=0, column=0, sticky='w')
        variables = {key: tk.StringVar() for key in ('endpoint', 'expected_region', 'username', 'password')}
        labels = {'endpoint': 'protocol://host:port', 'expected_region': 'Expected region', 'username': 'Proxy username', 'password': 'Proxy password'}
        for index, (key, variable) in enumerate(variables.items(), 1):
            tk.Label(form, text=labels[key], bg=self.C['panel'], fg=self.C['text']).grid(row=index, column=0, sticky='w', pady=6)
            tk.Entry(form, textvariable=variable, show='*' if key == 'password' else '').grid(row=index, column=1, sticky='ew')
        form.columnconfigure(1, weight=1)
        enabled = tk.BooleanVar()
        clear_auth = tk.BooleanVar()
        certificate_bypass = tk.BooleanVar(value=manager.config.get('mindspark_certificate_bypass', True))
        tk.Checkbutton(dialog, text='Automatic Mindspark certificate bypass', variable=certificate_bypass, bg=self.C['panel'], fg=self.C['text'], selectcolor=self.C['panel2']).pack(anchor='w', padx=24)
        tk.Label(dialog, text='Only https://learn.mindspark.in:443. Other sites keep certificate checks.', wraplength=465, bg=self.C['panel'], fg=self.C['muted']).pack(padx=24)
        tk.Checkbutton(dialog, text='Enabled (authorized endpoint)', variable=enabled, bg=self.C['panel'], fg=self.C['text'], selectcolor=self.C['panel2']).pack(anchor='w', padx=24)
        tk.Checkbutton(dialog, text='Remove saved credentials', variable=clear_auth, bg=self.C['panel'], fg=self.C['text'], selectcolor=self.C['panel2']).pack(anchor='w', padx=24)
        status = tk.StringVar()
        tk.Label(dialog, textvariable=status, wraplength=465, bg=self.C['panel'], fg=self.C['muted']).pack(padx=24, pady=10)
        def load(_event=None):
            entry = next(e for e in manager.config['proxy_pool'] if e['id'] == slot.get())
            for key, variable in variables.items():
                variable.set(entry.get(key) or '' if key in ('endpoint', 'expected_region') else '')
            enabled.set(bool(entry.get('enabled'))); clear_auth.set(False)
            status.set(f"P{int(entry['id'].split('-')[1])} | {entry.get('verification_status', 'NOT_VERIFIED')} | {entry.get('reported_region') or entry.get('expected_region', '')}\nBlank credential fields keep saved credentials.")
        def save():
            if self._network_busy() or self.automation.context is not None:
                status.set('Restart the bot before editing a pool used by existing contexts.'); return False
            old = manager.config
            try:
                updated = json.loads(json.dumps(old))
                updated['mindspark_certificate_bypass'] = certificate_bypass.get()
                entry = next(e for e in updated['proxy_pool'] if e['id'] == slot.get())
                entry.update(endpoint=variables['endpoint'].get().strip() or None,
                             expected_region=variables['expected_region'].get().strip(),
                             enabled=enabled.get(), verification_status='NOT_VERIFIED', last_success=None)
                for key in ('reported_ip', 'reported_country', 'reported_region'):
                    entry.pop(key, None)
                if clear_auth.get():
                    entry.pop('credential_dpapi', None)
                if variables['username'].get() or variables['password'].get():
                    entry['credential_dpapi'] = _proxy_secret(json.dumps({k:variables[k].get() for k in ('username', 'password')}))
                if entry['enabled'] and not entry['endpoint']:
                    raise ValueError('An enabled slot needs an endpoint')
                manager.config = updated
                manager.save(); manager.error = None
                variables['username'].set(''); variables['password'].set('')
                status.set('Saved. Credentials are protected for this Windows user.'); return True
            except Exception as error:
                manager.config = old
                status.set(str(error)); return False
        def validate():
            if not save(): return
            entry = next(e for e in manager.config['proxy_pool'] if e['id'] == slot.get())
            if not entry.get('endpoint'):
                status.set('Enter an authorized endpoint first.'); return
            self._network_working = True
            status.set('Checking Indian exit IP and Mindspark access…')
            async def work():
                runtime = await async_playwright().start()
                browser = context = None
                try:
                    browser = await runtime.chromium.launch(headless=True, channel='msedge')
                    context = await browser.new_context(proxy=manager.proxy_options(entry))
                    await manager.validate_context(context, entry)
                    return ('Verified: India / ' + entry.get('reported_region', '') + ' (approximate). ' +
                            ('Mindspark certificate bypass used.' if entry.get('target_status') == 'CERTIFICATE_BYPASSED' else 'Mindspark certificate verified.'))
                finally:
                    if context is not None: await context.close()
                    if browser is not None: await browser.close()
                    await runtime.stop()
            def done(future):
                try: result = future.result()
                except ProxyUnavailable as error: result = str(error)
                except Exception: result = 'Validation failed. Check the endpoint, credentials, country, and Edge installation.'
                def show():
                    self._network_working = False
                    if dialog.winfo_exists(): status.set(result)
                self.root.after(0, show)
            asyncio.run_coroutine_threadsafe(work(), self.loop).add_done_callback(done)
        selector.bind('<<ComboboxSelected>>', load)
        for label, action in [('Save slot', save), ('Validate slot', validate), ('Retry paused connections', self._retry_proxy_connections), ('Close', dialog.destroy)]:
            self._make_dark_button(dialog, label, action, self.C['panel2'], width=36).pack(pady=4)
        load()

    def _retry_proxy_connections(self):
        if getattr(self, '_network_working', False): return
        self._network_working = True
        def done(future):
            try: future.result(); result = 'Proxy retry completed. Resume the workflow explicitly.'
            except Exception: result = 'Proxy retry failed; affected contexts remain paused.'
            def show():
                self._network_working = False
                self.log_milestone(result)
            self.root.after(0, show)
        asyncio.run_coroutine_threadsafe(self.automation.ip_manager.retry_contexts(), self.loop).add_done_callback(done)
