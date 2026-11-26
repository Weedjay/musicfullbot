"""DOM adapter. Authenticated selectors must be inspected before enabling it."""
import time
import asyncio
import re
import json
import hashlib
import logging
from pathlib import Path
from .storage import ROOT, DATA, read, write

LOGGER = logging.getLogger('musicfull.musicful')


class EditorPreparationError(RuntimeError):
    """Readable UI failure, with untruncated automation evidence in diagnostics."""
    def __init__(self, stage, selector, cause, state):
        explanation = ('Há uma janela do Musicful sobre o editor. Confira a aba Musicful e feche o aviso antes de tentar novamente.'
                       if state.get('modal_visible') else
                       'O controle Instrumental está desabilitado no Musicful. Confira sua conta e o editor na aba Musicful.'
                       if state.get('disabled') else
                       'Confira o editor e os avisos na aba Musicful. Os detalhes completos estão em Logs e diagnóstico.')
        super().__init__('Não foi possível confirmar Simple com Instrumental. Nenhuma geração enviada. ' + explanation)
        self.diagnostic_details = {'stage': stage, 'selector': selector,
                                   'automation_error': str(cause)[:16000], 'editor_state': state}


class BatchIdentityError(RuntimeError):
    """Stop on changed or malformed batch identities without replacing them."""
    def __init__(self, reason, job, observed=()):
        super().__init__('Não foi possível confirmar os IDs deste lote. Execução pausada para evitar baixar outra música.')
        tracks = job.get('tracks', []) if isinstance(job, dict) else []
        self.diagnostic_details = {
            'reason': reason, 'expected_track_ids': tracks[:20] if isinstance(tracks, list) else [],
            'observed_track_ids': list(observed)[:20],
        }


class PromptMismatchError(RuntimeError):
    """Strict Styles comparison for legacy Custom / unidentified journals."""
    def __init__(self, expected_prompt, observed_prompt, track_id, job):
        super().__init__('Uma faixa nova não corresponde ao prompt desta execução. Download interrompido.')
        difference = next((index for index, (expected, observed) in enumerate(zip(expected_prompt, observed_prompt))
                           if expected != observed), min(len(expected_prompt), len(observed_prompt)))
        tracks, before = job.get('tracks', []), job.get('before', [])
        self.diagnostic_details = {
            'expected_prompt': expected_prompt, 'observed_prompt': observed_prompt, 'track_id': track_id,
            'expected_length': len(expected_prompt), 'observed_length': len(observed_prompt),
            'expected_utf16_length': len(expected_prompt.encode('utf-16-le', errors='surrogatepass')) // 2,
            'observed_utf16_length': len(observed_prompt.encode('utf-16-le', errors='surrogatepass')) // 2,
            'first_difference_index': difference, 'comparison': 'strip',
            'track_ids': tracks[:20], 'track_count': len(tracks),
            'before_ids': before[:20], 'before_count': len(before),
        }
        if 'mode' in job:
            self.diagnostic_details['mode'] = job['mode']


class Musicful:
    def __init__(self, page, stop, notify=None):
        self.page, self.stop = page, stop
        self.notify = notify or (lambda message: None)
        self.config = read(ROOT / 'musicful_selectors.json', {})
        self.journal = DATA / 'pending_generation.json'

    async def pause(self, seconds):
        await asyncio.sleep(seconds)
        if self.stop.is_set():
            raise InterruptedError('Execução interrompida.')

    async def check(self):
        keys = ('simple', 'description', 'instrumental', 'instrumental_toggle',
                'generate', 'track', 'track_id_attribute', 'ready', 'download')
        if not self.config.get('validated') or any(not self.config.get(k) for k in keys):
            raise RuntimeError('Integração pendente: seletores autenticados do Musicful ainda não foram validados. Consulte LEIA-ME.md.')
        from urllib.parse import urlparse
        host = urlparse(self.page.url).hostname or ''
        if host != 'musicful.ai' and not host.endswith('.musicful.ai'):
            raise RuntimeError('Faça login manual e retorne ao editor Musicful.')

    async def tracks(self):
        # Atomic snapshot: locator.all() returns positional locators. When new
        # cards are inserted between awaits those positions can point to the
        # same song twice. Read identities together and rebind by stable ID.
        attribute = self.config['track_id_attribute']
        prefix = self.config.get('track_id_prefix', '')
        identities = await self.page.locator(self.config['track']).evaluate_all(
            '(rows, attribute) => rows.filter(row => row.getClientRects().length > 0).map(row => row.getAttribute(attribute))', attribute)
        result = {}
        for identity in identities:
            if not identity or (prefix and not identity.startswith(prefix)):
                continue
            identifier = identity.removeprefix(prefix) if prefix else identity
            # Provisional cards can briefly contain undefined/null IDs.
            if not re.fullmatch(r'\d+', identifier):
                continue
            if identifier not in result:
                result[identifier] = self.page.locator(
                    f'{self.config["track"]}[{attribute}={json.dumps(identity)}]:visible').first
        return result

    async def generate(self, prompt, metadata=None):
        await self.check()
        existing = read(self.journal, None)
        if existing:
            raise RuntimeError('Existe um lote pendente. Ele deve ser retomado antes de gerar outro.')
        await self.wait_existing_generations()
        if self.stop.is_set():
            raise InterruptedError()
        await self.apply_prompt(prompt)
        before = set(await self.tracks())
        expected = self.config.get('tracks_per_generation')
        if isinstance(expected, bool) or not isinstance(expected, int) or expected < 1:
            raise RuntimeError('Quantidade por geração ainda não validada.')
        if self.stop.is_set():
            raise InterruptedError('Interrompido antes da solicitação de geração.')
        # The snapshot can take time. Recheck the editor after it, immediately
        # before submission; only preparation is ever retried.
        if not await self.editor_matches(prompt):
            await self.apply_prompt(prompt)
        if not await self.editor_matches(prompt):
            raise RuntimeError('Simple / Instrumental não confirmado. Nenhuma geração enviada.')
        if self.stop.is_set():
            raise InterruptedError('Interrompido antes da solicitação de geração.')
        # One click only. An uncertain result stops instead of spending credits twice.
        write(self.journal, {'prompt': prompt, 'before': sorted(before), 'expected': expected,
                             'tracks': [], 'saved': [], 'state': 'submitting',
                             'mode': 'simple', 'instrumental': True, 'metadata': metadata or {},
                             'editor_check': {'version': 1, 'mode': 'simple', 'instrumental': True,
                                              'prompt_sha256': self.prompt_digest(prompt)}})
        await self.page.locator(self.config['generate']).click()
        return await self.wait_generation()

    async def wait_existing_generations(self):
        selector = self.config.get('pending')
        if not selector:
            return
        deadline = time.monotonic() + 600
        notified = False
        while await self.page.locator(selector).count():
            if not notified:
                self.notify('Aguardando músicas que já estão em processamento no Musicful. Elas não serão contadas na nova tarefa.')
                notified = True
            if time.monotonic() > deadline:
                raise RuntimeError('O Musicful ainda está processando músicas anteriores. Nenhuma geração nova foi enviada.')
            await self.pause(1)

    async def editor_matches(self, prompt=None):
        simple = self.page.locator(self.config['simple'])
        description = self.page.locator(self.config['description'])
        switch = self.page.locator(self.config['instrumental'])
        generate = self.page.locator(self.config['generate'])
        for control in (simple, description, switch, generate):
            if await control.count() != 1:
                return False
        if (await simple.get_attribute('aria-pressed') != 'true'
                or not await description.is_visible()
                or not await switch.is_checked()
                or await switch.get_attribute('aria-checked') != 'true'
                or not await switch.is_enabled()
                or not await generate.is_visible()
                or not await generate.is_enabled()):
            return False
        return prompt is None or await description.input_value() == prompt

    async def editor_interaction_state(self):
        # Only geometry/DOM roles, never page text, input values or account data.
        return await self.page.locator(self.config['instrumental_toggle']).evaluate('''el => {
          const r=el.getBoundingClientRect(), style=getComputedStyle(el);
          const hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
          const form=el.closest('.basic-form'), footer=hit?.closest('.basic-form-submit-box');
          const input=el.querySelector('input[role="switch"]');
          const visible=n=>{const b=n.getBoundingClientRect(),s=getComputedStyle(n);return b.width>0&&b.height>0&&s.visibility!=='hidden'&&s.display!=='none'&&Number(s.opacity)!==0};
          return {receives_pointer:!!hit&&(hit===el||el.contains(hit)),
            same_form_footer:!!form&&!!footer&&footer.closest('.basic-form')===form,
            modal_visible:[...document.querySelectorAll('[aria-modal="true"],[role="dialog"],.el-overlay,.el-dialog,.el-message-box')].some(visible),
            target_visible:r.width>0&&r.height>0&&style.visibility!=='hidden'&&style.display!=='none',
            disabled:!input||input.disabled||input.getAttribute('aria-disabled')==='true'||el.classList.contains('is-disabled'),
            is_switch:!!input&&input.type==='checkbox',
            keyboard_safe:!!input&&!input.form,
            viewport:{width:innerWidth,height:innerHeight},
            target:{x:r.x,y:r.y,width:r.width,height:r.height},
            blocker:hit?{tag:hit.tagName,class:typeof hit.className==='string'?hit.className.slice(0,300):''}:null};
        }''')

    async def enable_instrumental(self):
        from playwright.async_api import Error as PlaywrightError
        switch=self.page.locator(self.config['instrumental'])
        toggle=self.page.locator(self.config['instrumental_toggle'])
        if await switch.count()!=1 or await toggle.count()!=1:
            raise RuntimeError('Controle Instrumental ausente ou ambíguo.')
        state=await self.editor_interaction_state()
        self._editor_state=state
        if state.get('modal_visible'):
            raise RuntimeError('Uma janela do site está sobre o editor.')
        if await self._coherent_instrumental(switch):
            return
        if state.get('disabled') or not await switch.is_enabled():
            raise RuntimeError('O controle Instrumental está desabilitado.')
        # A sticky submit footer can cover a geometrically visible switch in
        # short panes. First try normal scrolling, without changing site CSS.
        await toggle.evaluate('el=>el.scrollIntoView({block:"center",inline:"nearest"})')
        state=await self.editor_interaction_state()
        self._editor_state=state
        if await self._coherent_instrumental(switch):
            return
        def keyboard_allowed(value):
            return (value.get('same_form_footer') and value.get('target_visible')
                    and value.get('is_switch') and value.get('keyboard_safe')
                    and not value.get('modal_visible') and not value.get('disabled'))
        if not keyboard_allowed(state):
            try:
                await toggle.click()
                return
            except PlaywrightError:
                # A timeout can happen after a reactive change. Never toggle
                # an already-enabled control OFF while recovering preparation.
                if await self._coherent_instrumental(switch):
                    return
                state=await self.editor_interaction_state()
                self._editor_state=state
                if not keyboard_allowed(state):
                    raise
        # Real keyboard activation of the actual enabled checkbox. This is
        # limited to the observed own-form footer, never an unknown modal.
        state=await self.editor_interaction_state()
        self._editor_state=state
        if not keyboard_allowed(state) or not await switch.is_enabled():
            raise RuntimeError('O editor mudou durante a preparação do Instrumental.')
        if not await self._coherent_instrumental(switch):
            # Element Plus binds its switchValue handler to keydown.enter.
            # Space also performs the browser's default checkbox action and
            # can desynchronize the native checked value from Vue's model.
            await switch.press('Enter')

    async def _coherent_instrumental(self, switch):
        for _ in range(5):
            checked=await switch.is_checked()
            aria=await switch.get_attribute('aria-checked')
            if checked and aria=='true':
                return True
            if not checked and aria=='false':
                return False
            await self.pause(.1)
        raise RuntimeError('O estado do Instrumental não está consistente no editor.')

    async def apply_prompt(self, prompt=None):
        """Prepare Simple + Instrumental, never submitting inside a retry."""
        from playwright.async_api import Error as PlaywrightError
        last_error = ''
        stage,selector='Simple',self.config['simple']
        self._editor_state={}
        for attempt in range(3):
            if self.stop.is_set():
                raise InterruptedError()
            try:
                stage,selector='Simple',self.config['simple']
                simple = self.page.locator(self.config['simple'])
                await simple.wait_for(state='visible', timeout=5000)
                if await simple.count() != 1 or not await simple.is_visible():
                    raise RuntimeError('Aba Simple ausente ou ambígua. Faça login e abra AI Music.')
                if await simple.get_attribute('aria-pressed') != 'true':
                    await simple.click()
                stage,selector='Descrição',self.config['description']
                description = self.page.locator(self.config['description'])
                await description.wait_for(state='visible', timeout=5000)
                if await description.count() != 1:
                    raise RuntimeError('Song Description ambíguo.')
                if prompt is not None:
                    limit = await description.get_attribute('maxlength')
                    if limit and len(prompt.encode('utf-16-le')) // 2 > int(limit):
                        raise ValueError(f'O prompt excede o limite de {limit} caracteres do Musicful. Texto preservado; escolha ou edite o prompt.')
                    await description.fill(prompt)
                    await description.press('Tab')
                stage,selector='Instrumental',self.config['instrumental_toggle']
                switch=self.page.locator(self.config['instrumental'])
                if await switch.count()!=1:
                    raise RuntimeError('Controle Instrumental ausente ou ambíguo.')
                # Across prompts, an ON switch is only read, never activated
                # again. Preparation is needed only when it is coherently OFF.
                if not await self._coherent_instrumental(switch):
                    await self.enable_instrumental()
                # Re-resolve each control after reactive updates. Require two
                # observations so a transient value is not mistaken for a commit.
                stable = 0
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    await self.pause(0.2)
                    stable = stable + 1 if await self.editor_matches(prompt) else 0
                    if stable >= 2:
                        self.notify('Simple confirmado • Instrumental confirmado' + (' • Song Description conferido.' if prompt is not None else '.'))
                        return
                last_error = 'O editor não manteve Simple, descrição e Instrumental confirmados.'
            except (PlaywrightError, RuntimeError) as error:
                last_error = str(error)
            self.notify(f'Corrigindo Simple / Instrumental… tentativa {attempt + 1}/3. Nenhuma geração enviada.')
        try:
            self._editor_state=await self.editor_interaction_state()
        except Exception:
            pass
        raise EditorPreparationError(stage,selector,last_error,self._editor_state)

    @staticmethod
    def prompt_digest(prompt):
        return hashlib.sha256(prompt.encode('utf-8', errors='surrogatepass')).hexdigest()

    def validate_batch(self, job):
        if not isinstance(job, dict):
            raise BatchIdentityError('invalid-journal', job)
        if job.get('state') not in (None, 'submitting', 'waiting'):
            raise BatchIdentityError('invalid-journal-state', job)
        expected, prompt = job.get('expected'), job.get('prompt')
        if (isinstance(expected, bool) or not isinstance(expected, int) or expected < 1
                or expected != self.config.get('tracks_per_generation')
                or not isinstance(prompt, str) or not prompt.strip()):
            raise BatchIdentityError('invalid-prompt-or-count', job)
        before, tracks, saved = job.get('before'), job.get('tracks', []), job.get('saved', [])
        for identifiers in (before, tracks):
            if (not isinstance(identifiers, list)
                    or any(not isinstance(value, str) or not re.fullmatch(r'\d+', value) for value in identifiers)
                    or len(identifiers) != len(set(identifiers))):
                raise BatchIdentityError('invalid-or-duplicate-ids', job)
        if tracks and (len(tracks) != expected or set(tracks) & set(before)):
            raise BatchIdentityError('invalid-locked-batch', job)
        if (not isinstance(saved, list) or any(not isinstance(record, dict)
                or record.get('track_id') not in tracks for record in saved)
                or len({record['track_id'] for record in saved}) != len(saved)):
            raise BatchIdentityError('invalid-saved-ids', job)
        metadata = job.get('metadata', {})
        record = metadata.get('record', {}) if isinstance(metadata, dict) else {}
        if isinstance(record, dict) and 'styles' in record and record['styles'] != prompt:
            raise BatchIdentityError('prompt-metadata-changed', job)
        simple = job.get('mode') == 'simple' and job.get('instrumental') is True
        if 'editor_check' in job:
            if (not simple or not isinstance(job['editor_check'], dict)
                    or type(job['editor_check'].get('version')) is not int
                    or job['editor_check'] != {'version': 1, 'mode': 'simple', 'instrumental': True,
                                                     'prompt_sha256': self.prompt_digest(prompt)}):
                raise BatchIdentityError('editor-verification-changed', job)
        # Older Simple journals already followed the exact editor checks before
        # the single Create click. Keep their recorded mode and pinned IDs so a
        # pre-update batch can resume, without trusting the current editor text.
        return simple

    async def validate_track_styles(self, job, new, simple):
        selector = self.config.get('track_prompt')
        if not selector:
            return
        differences = []
        for identifier, row in new.items():
            field = row.locator(selector)
            if simple:
                # In Simple, .song-style contains generated style tags, not an
                # echo of Song Description. It is informative, never identity.
                from playwright.async_api import Error as PlaywrightError
                try:
                    if await field.count() != 1:
                        continue
                    applied = await field.inner_text(timeout=1500)
                except PlaywrightError:
                    continue  # Missing style text does not invalidate locked IDs.
                if applied.strip() != job['prompt'].strip():
                    differences.append({'track_id': identifier, 'observed_prompt': applied})
            else:
                applied = await field.inner_text()
                if applied.strip() != job['prompt'].strip():
                    raise PromptMismatchError(job['prompt'], applied, identifier, job)
        if differences:
            LOGGER.info('Estilos do Musicful diferem da descrição Simple; IDs do lote confirmados.',
                        extra={'event': 'simple_style_summary', 'details': {
                            'expected_prompt': job['prompt'], 'styles': differences,
                            'track_ids': job['tracks'], 'mode': 'simple',
                            'editor_verification': 'sha256' if 'editor_check' in job else 'legacy-simple',
                        }})

    async def wait_generation(self):
        job = read(self.journal, None)
        if not job:
            raise RuntimeError('Não há um lote registrado para retomar.')
        simple = self.validate_batch(job)
        before, expected = set(job['before']), job['expected']
        locked = list(job.get('tracks', []))
        deadline = time.monotonic() + 600
        previous_status = None
        while time.monotonic() < deadline:
            new = {key: row for key, row in (await self.tracks()).items() if key not in before}
            if len(new) > expected:
                raise RuntimeError('Faixas novas além do lote esperado. Verifique atividade externa na conta.')
            if locked:
                if set(new) - set(locked):
                    raise BatchIdentityError('locked-ids-replaced', job, new)
                new = {identifier: new[identifier] for identifier in locked if identifier in new}
            if len(new) == expected:
                if not locked:
                    locked = list(new)
                    job['tracks'] = locked
                    self.validate_batch(job)
                job['state'] = 'waiting'
                write(self.journal, job)
                ready = [await self.is_ready(row) for row in new.values()]
                status = f'Aguardando a minutagem: {sum(ready)} de {expected} músicas concluídas. O download MP3 começa quando ambas estiverem prontas.'
                if status != previous_status:
                    self.notify(status)
                    previous_status = status
                if all(ready):
                    await self.validate_track_styles(job, new, simple)
                    return locked
            await self.pause(1)
        raise RuntimeError('Geração sem conclusão confirmada. Não será repetida automaticamente.')

    async def is_ready(self, row):
        if 'is-pending' in (await row.get_attribute('class') or ''):
            return False
        duration = row.locator(self.config.get('duration', '.song-duration'))
        if await duration.count() != 1:
            return False
        value = (await duration.inner_text()).strip()
        if not re.fullmatch(r'(?:\d+:)?\d+:[0-5]\d', value) or not any(int(part) for part in value.split(':')):
            return False
        download = row.locator(self.config['ready'])
        return await download.count() == 1 and await download.is_visible()

    async def download(self, identifier, temporary):
        row = (await self.tracks()).get(identifier)
        if row is None:
            raise RuntimeError('Faixa da execução não encontrada.')
        if self.stop.is_set():
            raise InterruptedError()
        # Dismiss any menu left open by an earlier attempt. The site's portals
        # keep hidden MP3 items in the DOM, so a global text match is ambiguous.
        # The same menu dismissal, targeting the active editor in Simple mode.
        await self.page.locator(self.config['description']).click()
        await row.locator(self.config['download']).click(timeout=5000)
        option = await self.mp3_option()
        async with self.page.expect_download(timeout=30000) as event:
            await option.click(timeout=5000)
        download = await event.value
        # Temporary browser downloads can have arbitrary filenames. We chose
        # MP3 explicitly; validate its actual bytes before publishing as .mp3.
        suffix = '.mp3'
        target = Path(temporary) / 'download.mp3'
        task = asyncio.create_task(download.save_as(str(target)))
        deadline = time.monotonic() + 180
        try:
            while not task.done():
                if self.stop.is_set() or time.monotonic() > deadline:
                    await download.cancel()
                    raise InterruptedError('Download cancelado ou tempo excedido.')
                await asyncio.sleep(0.2)
            await task
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        failure = await download.failure()
        if failure:
            raise RuntimeError('Falha no download: ' + failure)
        return target, suffix

    async def mp3_option(self):
        selector = self.config.get('download_format') or '.song-download-item'
        if ':visible' not in selector:
            selector += ':visible'
        option = self.page.locator(selector).filter(
            has_text=re.compile(r'^\s*MP3\s*$'))
        await option.first.wait_for(state='visible', timeout=5000)
        if await option.count() != 1:
            raise RuntimeError('Mais de um menu MP3 está aberto. Feche os menus do Musicful e retome o lote; nenhuma geração nova será enviada.')
        return option
