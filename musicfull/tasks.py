import logging
import asyncio
import queue
import random
import tempfile
import threading
from datetime import datetime
from contextlib import AsyncExitStack
from pathlib import Path
from uuid import uuid4
from .browser import connect
from .downloads import commit_numbered, validate_audio
from .musicful import Musicful
from . import internal_browser
from .storage import DATA, read, write


LOGGER = logging.getLogger('musicfull.worker')
SHUTDOWN_TIMEOUT = 5


def command_summary(command, options):
    """Describe the requested operation without copying its private payload."""
    result = {'command': command if command in ('run', 'connect', 'stop', 'close', 'account.login') else 'unknown'}
    if command != 'run' or not isinstance(options, dict):
        return result
    prompt = options.get('prompt')
    prompt = prompt if isinstance(prompt, dict) else {}
    text = prompt.get('styles', '')
    text = text if isinstance(text, str) else ''
    details = {key: prompt[key][:200] for key in ('id', 'name', 'category')
               if isinstance(prompt.get(key), str)}
    details.update(length=len(text), utf16_length=len(text.encode('utf-16-le', errors='surrogatepass')) // 2)
    pool = options.get('pool', [])
    result.update(target=options.get('quantity') if isinstance(options.get('quantity'), int) else None,
                  random=options.get('random') if isinstance(options.get('random'), bool) else None,
                  prompt=details, pool_count=len(pool) if isinstance(pool, (list, tuple)) else 0)
    return result


class Worker:
    """All Playwright calls stay on one dedicated thread."""
    def __init__(self, events, embedded=None):
        self.events = events
        self.embedded = embedded
        self._integrated_active = False
        self._connected_embedded = None
        self.commands = queue.Queue()
        self.stop = threading.Event()
        self.user_stop = threading.Event()
        self.stop_queued = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def emit(self, kind, value):
        if kind in ('status', 'activity', 'error'):
            level = logging.ERROR if kind == 'error' else logging.INFO
            LOGGER.log(level, '%s', value, extra={'event': kind})
        self.events.put((kind, value))

    def report_error(self, error, command, message=None):
        LOGGER.exception('Falha na operação %s: %s', command, error,
                         exc_info=(type(error), error, error.__traceback__),
                         extra={'event': 'error', 'command': command,
                                'details': getattr(error, 'diagnostic_details', {})})
        # The exception above already includes its traceback and evidence.
        # Enqueue the same UI event without logging that error a second time.
        self.events.put(('error', str(error) if message is None else message))

    def submit(self, command, options):
        self.commands.put((command, options))

    def request_stop(self):
        """End this plan; a later Start uses the newly selected options."""
        LOGGER.info('Parada solicitada.', extra={'event': 'command_requested', 'details': {'command': 'stop'}})
        self.stop_queued.set()
        self.user_stop.set()
        self.stop.set()
        self.commands.put(('stop', {}))

    def end_execution(self, journal):
        """Detach a deliberately stopped batch, preserving its audit records."""
        execution_path = journal.with_name('execution.json')
        execution = read(execution_path, None)
        pending = read(journal, None)
        if execution and pending:
            known = {record['track_id'] for record in execution.get('saved', [])}
            for record in pending.get('saved', []):
                if record['track_id'] not in known:
                    execution.setdefault('saved', []).append(record)
                    known.add(record['track_id'])
            write(execution_path, execution)
        if execution and execution.get('state') not in ('complete', 'stopped'):
            execution['state'] = 'stopped'
            execution['stopped_at'] = datetime.now().astimezone().isoformat()
            write(execution_path, execution)
        if pending:
            archive = journal.parent / 'stopped_batches' / f'{uuid4().hex}.json'
            write(archive, {'execution': execution, 'generation': pending})
            journal.unlink()
        self.emit('status', 'Execução encerrada. Arquivos mantidos. Iniciar usará a pasta e a quantidade selecionadas.')

    def loop(self):
        try:
            asyncio.run(self.async_loop())
        except Exception as error:
            self.report_error(error, 'startup', 'Falha ao inicializar navegador: ' + str(error))
            self.emit('idle', None)

    async def shutdown_services(self, context, stack):
        """Close both services independently with cooperative cancellation."""
        phases = [('driver', stack.aclose)]
        if context is not None:
            phases.insert(0, ('browser-context', context.close))
        for phase, close in phases:
            started = asyncio.get_running_loop().time()
            try:
                await asyncio.wait_for(close(), timeout=SHUTDOWN_TIMEOUT)
                elapsed = asyncio.get_running_loop().time() - started
                # wait_for waits for cancellation cleanup. A third-party
                # coroutine can return late after suppressing CancelledError.
                if elapsed > SHUTDOWN_TIMEOUT:
                    LOGGER.warning('Serviço encerrou após o prazo solicitado: %s.', phase,
                                   extra={'event': 'shutdown_warning',
                                          'details': {'phase': phase, 'elapsed_seconds': round(elapsed, 3)}})
            except Exception:
                LOGGER.warning('Serviço não encerrou normalmente: %s.', phase, exc_info=True,
                               extra={'event': 'shutdown_warning', 'details': {'phase': phase}})

    async def async_loop(self):
        DATA.mkdir(parents=True, exist_ok=True)
        context = page = playwright = None
        # Opening the desktop UI does not need a browser-driver subprocess.
        # Keep initialization off the startup path until Connect is requested.
        async with AsyncExitStack() as stack:
            while True:
                command, options = await asyncio.to_thread(self.commands.get)
                try:
                    LOGGER.info('Comando do worker: %s', command,
                                extra={'event': 'command_started', 'details': command_summary(command, options)})
                    if command == 'close':
                        await self.shutdown_services(context, stack)
                        return
                    if command == 'stop':
                        try:
                            self.end_execution(DATA / 'pending_generation.json')
                        finally:
                            self.user_stop.clear()
                            self.stop_queued.clear()
                    if command == 'connect':
                        if not self.user_stop.is_set():
                            self.stop.clear()
                        integrated = options.get('browser', 'brave') == 'integrated'
                        reuse = (integrated and getattr(self, '_integrated_active', False)
                                 and context is not None and page is not None and not page.is_closed()
                                 and getattr(self, '_connected_embedded', None) is getattr(self, 'embedded', None))
                        if reuse:
                            # Reconnect means returning to the editor, without
                            # accumulating another CDP client for the same tab.
                            await page.goto(internal_browser.URL, wait_until='domcontentloaded', timeout=45000)
                        else:
                            if context is not None:
                                await context.close()
                            if getattr(self, '_integrated_active', False):
                                # Stop only our driver transport before changing
                                # providers. The native WebView remains owned by
                                # the root manager and must not be closed here.
                                await self.shutdown_services(None, stack)
                                playwright = None
                            context = page = None
                            self._integrated_active = False
                            self._connected_embedded = None
                            if playwright is None:
                                from playwright.async_api import async_playwright
                                playwright = await stack.enter_async_context(async_playwright())
                            if integrated:
                                try:
                                    context, page = await internal_browser.connect(playwright, getattr(self, 'embedded', None))
                                except Exception:
                                    # Failed attachment may already have opened
                                    # a CDP transport; release it before retry.
                                    await self.shutdown_services(None, stack)
                                    playwright = None
                                    raise
                                self._integrated_active = True
                                self._connected_embedded = self.embedded
                            else:
                                context, page = await connect(playwright, options.get('brave', ''), options.get('browser', 'brave'))
                        if self._integrated_active:
                            # A guest page has no editor controls yet. Connecting
                            # must still enable the explicit account.login action.
                            # The unchanged generation flow validates/prepares
                            # Simple and Instrumental when Start is requested.
                            self.emit('status', 'Musicful aberto dentro do aplicativo. Entre na conta pela aba Musicful ou pelo botão Entrar. Simple e Instrumental serão conferidos ao Iniciar.')
                        else:
                            editor = self.make_adapter(page)
                            try:
                                await editor.check()
                                await editor.apply_prompt()
                                self.emit('status', 'Navegador conectado • Simple e Instrumental preparados. Escolha o prompt e inicie.')
                            except (RuntimeError, ValueError) as error:
                                self.emit('status', 'Navegador aberto. Faça login manual no Musicful, se necessário. O modo instrumental será conferido ao iniciar. ' + str(error))
                    if command == 'account.login':
                        # Credentials belong only to this command. In particular,
                        # never send a Playwright fill exception to report_error.
                        try:
                            if (not getattr(self, '_integrated_active', False) or not page or page.is_closed()):
                                self.emit('error', 'Conecte o Musicful integrado antes de entrar na conta.')
                            else:
                                await internal_browser.login(page, options.get('email'), options.get('password'))
                                self.emit('status', 'Entrada enviada uma vez. Confira a conta na aba Musicful; se aparecer uma verificação, conclua-a manualmente.')
                        except Exception:
                            self.emit('error', internal_browser.LOGIN_ERROR)
                        finally:
                            options.pop('email', None)
                            options.pop('password', None)
                    if command == 'run':
                        if not page or page.is_closed():
                            raise RuntimeError('Clique em Conectar primeiro.')
                        await self.run(self.make_adapter(page), options)
                except InterruptedError:
                    self.emit('status', 'Execução interrompida. Arquivos já salvos foram mantidos.')
                except Exception as error:
                    self.report_error(error, command)
                finally:
                    # Stop is queued behind the active operation. Keep the UI
                    # busy until that command has finished detaching its plan.
                    if not self.stop_queued.is_set():
                        self.emit('idle', None)

    def make_adapter(self, page):
        notify = lambda text: self.emit('status', text)
        if getattr(self, '_integrated_active', False):
            return internal_browser.IntegratedMusicful(page, self.stop, self.embedded, notify)
        return Musicful(page, self.stop, notify)

    async def run(self, adapter, options):
        self._metric_execution = None
        try:
            await self.run_session(adapter, options)
        except InterruptedError:
            raise
        except Exception:
            execution = self._metric_execution
            if execution is None:
                # A failed host/session check must not erase a resumable task's
                # counters. Only reuse a ledger matching this requested plan.
                previous = read(adapter.journal.with_name('execution.json'), None)
                if (previous and previous.get('state') == 'running'
                        and previous.get('quantity') == options['quantity']
                        and Path(previous['folder']).resolve() == Path(options['folder']).resolve()):
                    execution = previous
            if execution is not None:
                execution['failures'] = execution.get('failures', 0) + 1
                write(adapter.journal.with_name('execution.json'), execution)
                self.emit_metrics(execution)
            else:
                self.emit('metrics', {'generated': 0, 'downloaded': 0, 'pending': options['quantity'],
                                      'failures': 1, 'target': options['quantity']})
            raise
        finally:
            if self.user_stop.is_set():
                self.end_execution(adapter.journal)
                self.user_stop.clear()

    def emit_metrics(self, execution):
        saved = execution.get('saved', [])
        generated = set(execution.get('generated_ids', [])) | {r['track_id'] for r in saved}
        downloaded = execution.get('completed_before', 0) + len(saved)
        self.emit('metrics', {'generated': execution.get('completed_before', 0) + len(generated),
                              'downloaded': downloaded,
                              'pending': max(0, execution['quantity'] - downloaded),
                              'failures': execution.get('failures', 0), 'target': execution['quantity']})

    async def run_session(self, adapter, options):
        quantity = options['quantity']
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            raise ValueError('Informe uma quantidade inteira maior que zero.')
        await adapter.check()
        execution_path = adapter.journal.with_name('execution.json')
        execution = read(execution_path, None)
        recovery = read(adapter.journal, None)
        downloaded = set(options['downloaded_ids'])
        acknowledged = set(options.get('acknowledged_ids', []))
        if execution and execution.get('state') == 'stopped':
            # Finish detaching a pending journal after a crash during Stop.
            if adapter.journal.exists():
                self.end_execution(adapter.journal)
            recovery = None
            execution = None
        if execution:
            previous_quantity = execution.get('quantity')
            satisfied = (isinstance(previous_quantity, int) and previous_quantity > 0
                         and execution.get('completed_before', 0) + len(execution.get('saved', [])) >= previous_quantity)
            if execution.get('state') == 'complete' or satisfied:
                # The final receipt can reach disk before the completion flag.
                # Finalize that old job before comparing it to the new UI plan.
                execution['state'] = 'complete'
                write(execution_path, execution)
                if adapter.journal.exists():
                    self.end_execution(adapter.journal)
                execution = None
                recovery = None
        if (execution and not adapter.journal.exists()
                and execution.get('completed_before', 0) == 0
                and not execution.get('saved')):
            # Preflight can fail before Musicful writes its submission journal.
            # No request or saved file exists, so the current UI plan is safe.
            execution = None
        if not execution:
            metadata = recovery.get('metadata', {}) if recovery else {}
            if recovery and not metadata.get('record'):
                raise RuntimeError('Lote pendente sem metadados. Verifique pending_generation.json.')
            execution = {'folder': metadata.get('folder', options['folder']),
                         'quantity': metadata.get('quantity', quantity),
                         'completed_before': metadata.get('completed_before', 0),
                         'saved': [], 'state': 'running',
                         'plan': {key: options[key] for key in ('random', 'prompt', 'pool')}}
        same_folder = Path(execution['folder']).resolve() == Path(options['folder']).resolve()
        if not same_folder or execution['quantity'] != quantity:
            # Start with a different destination/target means a new task. Keep
            # receipts and detach the old batch instead of trapping the user
            # behind a requirement to return to the previous folder.
            previous_records = list(execution.get('saved', []))
            if recovery:
                previous_records.extend(recovery.get('saved', []))
            else:
                write(adapter.journal.parent / 'stopped_batches' / f'{uuid4().hex}.json',
                      {'execution': execution, 'reason': 'new-plan'})
            self.end_execution(adapter.journal)
            for record in previous_records:
                identifier = record['track_id']
                if identifier not in downloaded and identifier not in acknowledged:
                    self.emit('history', record)
                downloaded.add(identifier)
            execution = {'folder': options['folder'], 'quantity': quantity,
                         'completed_before': 0, 'saved': [], 'state': 'running',
                         'plan': {key: options[key] for key in ('random', 'prompt', 'pool')}}
            recovery = None
            self.emit('status', 'Nova tarefa iniciada na pasta selecionada. As músicas da tarefa anterior foram mantidas.')
        # A batch remains on disk until its saved records reach the durable run
        # ledger. A restart between batches therefore retains the full count.
        known = {record['track_id'] for record in execution['saved']}
        if recovery:
            metadata = recovery.get('metadata', {})
            if metadata.get('folder') != execution['folder'] or metadata.get('quantity') != quantity:
                raise RuntimeError('O lote pendente pertence a outra execução. Nenhuma geração nova foi enviada.')
            for record in recovery.get('saved', []):
                if record['track_id'] not in known:
                    execution['saved'].append(record)
                    known.add(record['track_id'])
        count = execution.get('completed_before', 0) + len(execution['saved'])
        for record in execution['saved']:
            if record['track_id'] not in downloaded and record['track_id'] not in acknowledged:
                self.emit('history', record)
            downloaded.add(record['track_id'])
        options = dict(options, **execution.get('plan', {}))
        write(execution_path, execution)
        self._metric_execution = execution
        self.emit_metrics(execution)
        self.emit('progress', (count, quantity))
        while count < options['quantity']:
            if self.stop.is_set():
                raise InterruptedError()
            recovery = read(adapter.journal, None)
            if recovery:
                prompt = recovery['metadata']['record']
                self.emit('status', f'Retomando {prompt["name"]}. Aguardando a duração das duas músicas, sem clicar novamente em Create Song…')
                tracks = await adapter.wait_generation()
                execution['generated_ids'] = sorted(set(execution.get('generated_ids', [])) | set(tracks))
                tracks = [identifier for identifier in tracks if identifier not in downloaded]
            else:
                prompt = random.choice(options['pool']) if options['random'] else options['prompt']
                self.emit('status', f'Preparando {prompt["name"]} em Simple com Instrumental. Aguardando as durações para baixar MP3…')
                tracks = await adapter.generate(prompt['styles'], {
                    'record': prompt, 'folder': options['folder'], 'quantity': options['quantity'], 'completed_before': count})
            if not tracks and not recovery:
                raise RuntimeError('Nenhuma faixa identificada. Execução pausada para evitar novas solicitações.')
            if len(tracks) != len(set(tracks)):
                raise RuntimeError('Identificadores de faixa duplicados. Execução pausada.')
            execution['generated_ids'] = sorted(set(execution.get('generated_ids', [])) | set(tracks))
            write(execution_path, execution)
            self.emit_metrics(execution)
            remaining = options['quantity'] - count
            if len(tracks) > remaining:
                self.emit('activity', f'Último lote gerou {len(tracks)} faixas; somente {remaining} serão baixadas. Excedentes ficam no Musicful.')
            for identifier in tracks[:remaining]:
                if identifier in downloaded:
                    raise RuntimeError('Faixa já registrada no histórico. Execução parada para evitar duplicação.')
                if self.stop.is_set():
                    raise InterruptedError()
                self.emit('status', f'Baixando e validando áudio {count + 1}/{options["quantity"]}…')
                with tempfile.TemporaryDirectory(prefix='musicfull-') as temporary:
                    source, suffix = await adapter.download(identifier, temporary)
                    validate_audio(source, self.stop, expected_format='mp3')
                    if self.stop.is_set():
                        raise InterruptedError()
                    target = commit_numbered(source, options['folder'], suffix)
                record = {'file': target.name, 'path': str(target), 'date': datetime.now().astimezone().isoformat(),
                          'category': prompt['category'], 'prompt': prompt['styles'], 'track_id': identifier}
                downloaded.add(identifier)
                count += 1
                job = read(adapter.journal, None)
                job['saved'].append(record)
                write(adapter.journal, job)
                execution['saved'].append(record)
                write(execution_path, execution)
                self.emit('history', record)
                self.emit('progress', (count, options['quantity']))
                self.emit_metrics(execution)
            adapter.journal.unlink(missing_ok=True)
        execution['state'] = 'complete'
        write(execution_path, execution)
        adapter.journal.unlink(missing_ok=True)
        self.emit('status', f'Concluído: {count} áudios validados e salvos.')
