"""Authenticated loopback adapter for the desktop web UI.

Core Worker/Store/browser/download behaviour stays in its existing modules.
The host owns native dialogs/window lifecycle and must marshal host_dispatch to
its UI thread. Importing this module creates no Store, Worker or native window.

Client contract (v1):
  GET /api/state: revisions, session, safe settings, runtime and actual counts.
  GET /api/library?offset=0&limit=5000&category=&q=&favorite=false
  GET /api/history?offset=0&limit=100; GET /api/diagnostics?level=Todos&q=
  GET /api/media/<history-id>: authenticated audio; fetch Blob then object URL.
  POST /api/action: {action, payload, requestId?}; result or structured error.
  GET /api/operations/<operationId>: pending, complete/result, or error.

Actions: connection.connect; generation.start/stop; settings.save;
library.add/favorite/import/export; history.open/remove/delete_file/clear;
dialog.folder/brave; diagnostics.export/copy; window.minimize/maximize/close.
Start's random pool and receipts are constructed from Store, never supplied by
JS. Manual text needs no catalog ID and becomes only an execution-local copy.
Existing prompts cannot be edited/deleted; imports append and skip known IDs or
normalized text. Favorite metadata is an explicit organizational action.
Destructive confirmations are HTML UI confirmed=true; import confirmation comes
before its native picker. Native host returns Future/path/None and handles only
native dialogs, clipboard/open-path and window commands; bridge persists results.
history.clear requires confirmed=true and an idle session. It removes records
only, preserving audio files, acknowledged track IDs and generation metrics.

Security: host=127.0.0.1 only; ephemeral bearer in URL fragment; exact Host/Origin;
no CORS, arbitrary file routes, dynamic Python dispatch or secret settings dump.
Root lifecycle: begin_close(), stop/close/join Worker cooperatively, drain final
events, save Store, then close server/diagnostics on the host's chosen schedule.
"""

from collections import OrderedDict, deque
from concurrent.futures import Future
import copy
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import math
import mimetypes
from pathlib import Path
import queue
import secrets
import threading
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import uuid4

from . import paths
from .diagnostics import redact_text
from .presentation import SessionTiming
from .storage import ROOT, normalized_prompt, validate_library, write
from .version import APP_VERSION, BUILD_ID

LOGGER = logging.getLogger('musicfull.desktop')
PROMPT_FIELDS = ('id', 'name', 'category', 'subcategory', 'styles', 'tags', 'favorite', 'source', 'source_id')
HISTORY_FIELDS = ('file', 'path', 'date', 'category', 'prompt', 'track_id')
METRIC_FIELDS = ('generated', 'downloaded', 'pending', 'failures', 'target')
SUPPORTED_BROWSERS = ('integrated', 'brave', 'chrome')


class BridgeError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.status = code, status


def _integer(value, name, minimum=0, maximum=None):
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        raise BridgeError('invalid_input', f'Valor inválido: {name}.')
    return value


def _text(value, name, maximum=16000):
    if not isinstance(value, str) or len(value) > maximum or '\x00' in value:
        raise BridgeError('invalid_input', f'Texto inválido: {name}.')
    return value


def _record_id(record):
    value = [record.get(key, '') for key in ('track_id', 'path', 'date', 'file')]
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode('utf-8')).hexdigest()[:24]


def _strict_json(text):
    def invalid(value):
        raise ValueError('Valores JSON não finitos não são permitidos.')
    return json.loads(text, parse_constant=invalid)


def _musical_text(value):
    value = _text(value, 'prompt')
    try:
        units = len(value.encode('utf-16-le')) // 2
    except UnicodeError:
        raise BridgeError('invalid_input', 'O prompt contém caracteres Unicode inválidos.')
    if not value.strip():
        raise BridgeError('invalid_input', 'Escreva ou selecione o prompt da sua música.')
    if units > 200:
        raise BridgeError('prompt_too_long', 'O prompt deve ter até 200 caracteres UTF-16.')
    return value


class DesktopBridge:
    def __init__(self, store, worker, events, diagnostics=None, host_dispatch=None, *, allow_generation=True, embedded=None):
        self.store, self.worker, self.events = store, worker, events
        self.embedded = embedded
        # An old provider preference changes only in memory until the next
        # ordinary save. Existing browser-profile directories stay untouched.
        self.store.settings['browser'] = self._effective_browser()
        self.store.settings['theme'] = self._effective_theme()
        self.diagnostics, self.host_dispatch = diagnostics, host_dispatch
        self.allow_generation = allow_generation
        self.lock = threading.RLock()
        self.revision = self.library_revision = self.history_revision = 1
        self.busy = self.running = self.stopping = self.connected = self.closing = False
        self.status = 'Pronto para criar suas músicas.'
        self.metrics = dict.fromkeys(METRIC_FIELDS, 0)
        self.progress = {'downloaded': 0, 'target': 0, 'ratio': 0}
        self.activity = deque(maxlen=200)
        self.timing = SessionTiming()
        self._active = None
        self._connecting_browser = self._connected_browser = None
        self._failed = False
        self._operations = OrderedDict()
        self._host_finished = queue.Queue()
        self._requests = OrderedDict()
        self._stop = threading.Event()
        self._pump = None

    def _effective_browser(self):
        provider = self.store.settings.get('browser', 'integrated')
        return provider if provider in SUPPORTED_BROWSERS else 'integrated'

    def _embedded_status(self):
        """Expose presentation state only, never CDP endpoints or profile paths."""
        try:
            value = self.embedded.status() if self.embedded is not None else {}
        except Exception:
            value = {'error': True}
        value = value if isinstance(value, dict) else {}
        result = {key: value.get(key) is True for key in ('ready', 'visible', 'disposed', 'downloading')}
        result['available'] = self.embedded is not None and self.host_dispatch is not None
        result['error'] = 'Não foi possível abrir o Musicful integrado.' if value.get('error') else ''
        try:
            url = urlsplit(str(value.get('url', '')))
        except ValueError:
            url = urlsplit('')
        result['url'] = (url.scheme+'://'+url.netloc+url.path) if (url.scheme == 'https'
            and (url.hostname == 'musicful.ai' or str(url.hostname).endswith('.musicful.ai'))
            and not url.username and not url.password) else ''
        return result

    def _effective_theme(self):
        theme = self.store.settings.get('theme', 'light')
        return theme if theme in ('dark', 'light') else 'light'

    def start(self):
        if self._pump is None:
            self._pump = threading.Thread(target=self._event_loop, name='musicfull-web-events', daemon=True)
            self._pump.start()
        return self

    def close(self):
        self.begin_close()
        self._stop.set()
        if self._pump is not None and self._pump is not threading.current_thread():
            self._pump.join(timeout=2)

    def begin_close(self):
        """Host calls this before requesting cooperative Worker shutdown."""
        with self.lock:
            if not self.closing:
                self.closing = True
                self.revision += 1

    def _event_loop(self):
        while not self._stop.wait(.1):
            try:
                self.drain_events()
            except Exception:
                LOGGER.exception('Falha ao atualizar o estado da interface desktop.')

    def drain_events(self):
        self._drain_host_completions()
        changed_history = False
        with self.lock:
            for _ in range(2000):
                try:
                    kind, value = self.events.get_nowait()
                except queue.Empty:
                    break
                self.revision += 1
                if kind in ('status', 'error', 'activity'):
                    safe = redact_text(str(value))
                    self.activity.append({'kind': kind, 'message': safe})
                    if kind != 'activity':
                        self.status = safe
                    if kind == 'error':
                        self._failed = True
                elif kind == 'history' and isinstance(value, dict):
                    if not any(_record_id(item) == _record_id(value) for item in self.store.history):
                        self.store.history.append(copy.deepcopy(value))
                        changed_history = True
                elif kind == 'metrics' and isinstance(value, dict):
                    self.metrics = {key: value.get(key, 0) for key in METRIC_FIELDS}
                    self.timing.observe(self.metrics['downloaded'], self.metrics['target'])
                elif kind == 'progress' and isinstance(value, (tuple, list)) and len(value) == 2:
                    downloaded, target = value
                    self.progress = {'downloaded': downloaded, 'target': target,
                                     'ratio': downloaded / target if target else 0}
                elif kind == 'idle':
                    if self._active == 'connect':
                        self._connected_browser = self._connecting_browser if not self._failed else None
                        self.connected = not self._failed and self._connected_browser == self._effective_browser()
                    self.busy = self.running = self.stopping = False
                    self.timing.stop()
                    self._active = None
            if changed_history:
                self.history_revision += 1
                self.store.save_history()

    def state(self):
        with self.lock:
            settings = {key: self.store.settings.get(key, '' if key != 'quantity' else 10)
                        for key in ('folder', 'brave', 'quantity')}
            if not settings['folder']:
                try:
                    settings['folder'] = str(paths.default_songs_directory())
                except OSError:
                    pass
            settings['theme'] = self._effective_theme()
            settings['browser'] = self._effective_browser()
            from . import browser as browsers
            browser_status = getattr(browsers, 'list_browser_status', lambda: {})()
            browser_status['integrated'] = {'id': 'integrated', 'name': 'Musicful integrado',
                'available': self.embedded is not None and self.host_dispatch is not None,
                'installed': self.embedded is not None}
            return {'revision': self.revision, 'libraryRevision': self.library_revision,
                    'historyRevision': self.history_revision,
                    'diagnosticRevision': self.diagnostics.revision if self.diagnostics else 0,
                    'runtime': {'version': APP_VERSION, 'build': BUILD_ID,
                                'author': 'Sebastian Freitas',
                                'trial': False, 'embeddedStatus': self._embedded_status(),
                                'workerAlive': self._worker_alive(), 'browsers':
                                    [browser_status[provider] for provider in SUPPORTED_BROWSERS if provider in browser_status]},
                    'capabilities': {'host': self.host_dispatch is not None, 'generation': self.allow_generation},
                    'session': {'busy': self.busy, 'running': self.running, 'stopping': self.stopping, 'closing': self.closing,
                                'connected': self.connected, 'status': self.status,
                                'authenticationVerified': False, 'creditsVerified': False,
                                'connectionBrowser': self._connected_browser,
                                'progress': copy.deepcopy(self.progress), 'metrics': copy.deepcopy(self.metrics),
                                'elapsed': self.timing.elapsed, 'eta': self.timing.eta,
                                'elapsedText': self.timing.elapsed_text, 'etaText': self.timing.eta_text,
                                'activity': list(self.activity)},
                    'settings': copy.deepcopy(settings),
                    'counts': {'prompts': len(self.store.library), 'history': len(self.store.history)}}

    def library(self, *, offset=0, limit=5000, category='', q='', favorite=False):
        _integer(offset, 'offset'); _integer(limit, 'limit', 1, 5000)
        with self.lock:
            from .visual_assets import CATEGORY_ASSETS, BRAND_ASSET
            categories = OrderedDict()
            for item in self.store.library:
                entry = categories.setdefault(item['category'], {'name': item['category'], 'count': 0,
                    'subcategories': [], 'art': '/assets/premium/'+CATEGORY_ASSETS.get(item['category'], BRAND_ASSET)})
                entry['count'] += 1
                variation = item.get('subcategory')
                if variation and variation not in entry['subcategories']:
                    entry['subcategories'].append(variation)
            query = q.casefold()
            items = [item for item in self.store.library if (not category or item['category'] == category)
                     and (not favorite or item.get('favorite', False))
                     and (not query or query in ' '.join(str(item.get(key, '')) for key in PROMPT_FIELDS).casefold())]
            return {'items': [{key: copy.deepcopy(item[key]) for key in PROMPT_FIELDS if key in item}
                              for item in items[offset:offset+limit]],
                    'total': len(items), 'categories': list(categories.values()), 'revision': self.library_revision}

    def history(self, *, offset=0, limit=100):
        _integer(offset, 'offset'); _integer(limit, 'limit', 1, 500)
        with self.lock:
            records = self.store.history[::-1]
            return {'items': [dict(id=_record_id(item), **{key: copy.deepcopy(item[key]) for key in HISTORY_FIELDS if key in item})
                              for item in records[offset:offset+limit]],
                    'total': len(records), 'revision': self.history_revision}

    def diagnostic_records(self, *, level='Todos', q=''):
        with self.lock:
            if not self.diagnostics:
                return {'items': [], 'text': '', 'revision': 0}
            return {'items': self.diagnostics.snapshot(level=level, query=q)[-300:],
                    'text': self.diagnostics.render(level=level, query=q), 'revision': self.diagnostics.revision}

    def _worker_alive(self):
        return self.worker is not None and self.worker.thread.is_alive()

    def _ready(self):
        if not self._worker_alive():
            raise BridgeError('worker_unavailable', 'Reinicie o aplicativo para inicializar o navegador.', 409)
        if self.busy:
            raise BridgeError('busy', 'Aguarde a operação atual terminar.', 409)

    def _save_library(self, items):
        self.store.library = validate_library(items)
        try:
            self.store.save()
        finally:
            self.library_revision += 1
            self.revision += 1

    def _find_history(self, identifier):
        for record in self.store.history:
            if _record_id(record) == identifier:
                return record
        raise BridgeError('not_found', 'Registro não encontrado.', 404)

    def _history_path(self, record):
        path = Path(record['path']).expanduser().resolve()
        if path.suffix.casefold() not in ('.mp3', '.wav', '.flac', '.m4a', '.ogg'):
            raise BridgeError('invalid_file', 'O registro não identifica um arquivo de áudio.', 409)
        data = Path(self.store._data).resolve()
        if any(path.is_relative_to(data/name) for name in ('browser-profile', 'browser-profiles', 'ui-profile',
                                                          'webview-profile', 'recovery', 'stopped_batches')):
            raise BridgeError('protected_file', 'Arquivo interno protegido.', 403)
        return path

    def media_path(self, identifier):
        with self.lock:
            path = self._history_path(self._find_history(identifier))
            if not path.is_file():
                raise BridgeError('not_found', 'O arquivo não foi encontrado.', 404)
            return path

    def dispatch(self, action, payload=None, request_id=None):
        if payload is None:
            payload = {}
        if not isinstance(action, str) or not isinstance(payload, dict):
            raise BridgeError('invalid_input', 'Ação inválida.')
        with self.lock:
            if self.closing and action not in ('generation.stop', 'window.close'):
                raise BridgeError('closing', 'O aplicativo está sendo encerrado.', 409)
            # Credentials must never be hashed, journaled or retained in the
            # idempotency cache, including when a caller supplies requestId.
            if action == 'account.login':
                return self._dispatch(action, payload)
            signature = hashlib.sha256(json.dumps([action, payload], sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()
            if request_id is not None:
                _text(request_id, 'requestId', 128)
                if not request_id:
                    raise BridgeError('invalid_input', 'requestId vazio.')
                previous = self._requests.get(request_id)
                if previous:
                    if previous[0] != signature:
                        raise BridgeError('request_conflict', 'requestId já utilizado por outra ação.', 409)
                    return copy.deepcopy(previous[1])
            result = self._dispatch(action, payload)
            if request_id:
                self._requests[request_id] = (signature, copy.deepcopy(result))
                while len(self._requests) > 256:
                    self._requests.popitem(last=False)
            return result

    def _dispatch(self, action, payload):
        if action == 'settings.save':
            if set(payload)-{'folder', 'brave', 'quantity', 'theme', 'browser'}:
                raise BridgeError('invalid_input', 'Configuração desconhecida.')
            for key, value in payload.items():
                if key == 'quantity':
                    _integer(value, key, 1)
                else:
                    _text(value, key, 4096)
                if key == 'theme' and value not in ('dark', 'light'):
                    raise BridgeError('invalid_input', 'Tema inválido.')
                if key == 'browser' and value not in SUPPORTED_BROWSERS:
                    raise BridgeError('invalid_input', 'Navegador inválido.')
            if 'browser' in payload and payload['browser'] != self._effective_browser():
                self.connected = False
            self.store.settings.update(payload)
            self.store.save()
        elif action in ('connection.connect', 'musicful.open'):
            self._ready()
            if action == 'musicful.open':
                if self.host_dispatch is None or self.embedded is None:
                    raise BridgeError('host_unavailable', 'O Musicful integrado está disponível no aplicativo desktop.', 409)
                self.store.settings['browser'] = 'integrated'
            self.store.save()
            self.busy, self.connected, self._failed, self._active = True, False, False, 'connect'
            label = {'integrated': 'Musicful integrado', 'brave': 'Brave', 'chrome': 'Google Chrome'}[self._effective_browser()]
            self.status = f'Abrindo {label} com sessão própria…'
            options = copy.deepcopy(self.store.settings)
            options['browser'] = self._effective_browser()
            self._connecting_browser = options['browser']
            if options['browser'] != 'brave':
                options['brave'] = ''  # Legacy explicit path belongs only to Brave.
            self.worker.submit('connect', options)
        elif action == 'account.login':
            self._ready()
            if not self.connected or self._connected_browser != 'integrated' or self._effective_browser() != 'integrated':
                raise BridgeError('not_connected', 'Conecte o Musicful integrado antes de entrar.', 409)
            if set(payload) - {'email', 'password'}:
                raise BridgeError('invalid_input', 'Campos de login inválidos.')
            email = _text(payload.get('email'), 'email', 1024).strip()
            password = _text(payload.get('password'), 'password', 4096)
            if not email or not password:
                raise BridgeError('invalid_input', 'Informe seu e-mail e sua senha da Musicful.')
            self.busy, self._failed, self._active = True, False, 'account.login'
            self.status = 'Entrando no Musicful integrado…'
            try:
                self.worker.submit('account.login', {'email': email, 'password': password})
            except Exception:
                self.busy, self._active = False, None
                # Do not propagate exceptions containing automation call logs.
                raise BridgeError('login_unavailable', 'Não foi possível enviar o login. Conclua a entrada diretamente no site.', 409) from None
        elif action == 'generation.start':
            if not self.allow_generation:
                raise BridgeError('generation_unavailable', 'Geração indisponível nesta sessão de validação.', 409)
            self._ready()
            if not self.connected or self._connected_browser != self._effective_browser():
                raise BridgeError('not_connected', 'Conecte o navegador selecionado antes de iniciar.', 409)
            quantity = _integer(payload.get('quantity'), 'quantity', 1)
            random_each = payload.get('random', False)
            if type(random_each) is not bool:
                raise BridgeError('invalid_input', 'Modo aleatório inválido.')
            selected = next((copy.deepcopy(item) for item in self.store.library if item['id'] == payload.get('promptId')), None)
            category = payload.get('category') or (selected['category'] if selected else 'Personalizado')
            category = _text(category, 'category', 1024).strip() or 'Personalizado'
            variation = payload.get('subcategory', '')
            if random_each:
                pool = [copy.deepcopy(item) for item in self.store.library if item['category'] == category
                        and (variation in ('', None, 'Todas as variações') or item.get('subcategory') == variation)]
                if not pool:
                    raise BridgeError('invalid_input', 'Selecione um estilo com prompts para o modo aleatório.')
                for item in pool:
                    _musical_text(item['styles'])
                if selected is None or selected['id'] not in {item['id'] for item in pool}:
                    selected = copy.deepcopy(pool[0])
            else:
                text = _musical_text(payload.get('text', selected['styles'] if selected else ''))
                if selected is None or text != selected['styles']:
                    selected = {'id': 'manual-'+uuid4().hex, 'name': 'Prompt personalizado',
                                'category': category, 'styles': text}
                pool = []  # Manual execution does not add/edit any library record.
            folder_text = self.store.settings.get('folder', '') or self.state()['settings']['folder']
            if not folder_text:
                raise BridgeError('invalid_input', 'Selecione uma pasta de destino existente.')
            folder = paths.prepare_default_songs_directory(Path(folder_text).expanduser())
            if not folder.is_dir():
                raise BridgeError('invalid_input', 'Selecione uma pasta de destino existente.')
            self.store.settings.update(quantity=quantity, folder=str(folder))
            self.store.save()
            options = {'quantity': quantity, 'folder': str(folder.resolve()), 'random': random_each,
                       'browser': self._effective_browser(),
                       'pool': pool, 'prompt': selected,
                       'downloaded_ids': [record.get('track_id') for record in self.store.history],
                       'acknowledged_ids': list(self.store.receipts)}
            self.worker.stop.clear()
            self.timing.start()
            self.progress = {'downloaded': 0, 'target': quantity, 'ratio': 0}
            self.busy, self.running, self._failed, self._active = True, True, False, 'run'
            self.worker.submit('run', options)
        elif action == 'generation.stop':
            if not self._worker_alive():
                raise BridgeError('worker_unavailable', 'Reinicie o aplicativo para finalizar a tarefa.', 409)
            if not self.stopping:
                self.busy = self.stopping = True
                self.status = 'Finalizando a tarefa. Os arquivos já salvos serão mantidos.'
                self.worker.request_stop()
        elif action in ('library.add', 'library.save', 'library.favorite', 'library.delete'):
            if action == 'library.delete':
                raise BridgeError('readonly', 'A biblioteca permite acrescentar prompts e organizar favoritos.', 409)
            if action in ('library.add', 'library.save'):
                item = payload.get('item')
                if not isinstance(item, dict):
                    raise BridgeError('invalid_input', 'Prompt inválido.')
                if item.get('id') and any(value['id'] == item['id'] for value in self.store.library):
                    raise BridgeError('readonly', 'Prompts existentes são somente leitura. Acrescente um novo prompt.', 409)
                identifier = 'custom-'+uuid4().hex
                for key in ('name', 'category', 'styles'):
                    _text(item.get(key), key)
                _musical_text(item['styles'])
                if 'subcategory' in item:
                    _text(item['subcategory'], 'subcategory', 1024)
                if ('favorite' in item and type(item['favorite']) is not bool) or not isinstance(item.get('tags', []), list):
                    raise BridgeError('invalid_input', 'Favorito ou etiquetas inválidos.')
                if not all(isinstance(tag, str) for tag in item.get('tags', [])):
                    raise BridgeError('invalid_input', 'As etiquetas devem ser textos.')
                editable = ('name', 'category', 'subcategory', 'styles', 'tags', 'favorite')
                value = {**{key: item[key] for key in editable if key in item}, 'id': identifier, 'source': 'custom'}
                value['name'], value['category'] = value['name'].strip(), value['category'].strip()
                items = self.store.library+[value]
            else:
                identifier = payload.get('id')
                previous = next((value for value in self.store.library if value['id'] == identifier), None)
                if previous is None:
                    raise BridgeError('not_found', 'Prompt não encontrado.', 404)
                if type(payload.get('favorite')) is not bool:
                    raise BridgeError('invalid_input', 'Favorito inválido.')
                items = [dict(value, favorite=payload['favorite']) if value['id'] == identifier else value for value in self.store.library]
            self._save_library(items)
            return {'ok': True, 'id': identifier, 'revision': self.revision}
        elif action == 'history.clear':
            if payload.get('confirmed') is not True:
                raise BridgeError('confirmation_required', 'Confirme a limpeza do histórico. Os áudios serão mantidos.', 409)
            if self.busy or self.running or self.stopping:
                raise BridgeError('busy', 'Aguarde a operação atual terminar antes de limpar o histórico.', 409)
            previous_history, previous_receipts = self.store.history, self.store.receipts.copy()
            self.store.receipts.update(record['track_id'] for record in previous_history if record.get('track_id'))
            self.store.history = []
            try:
                self.store.save()
            except Exception:
                self.store.history, self.store.receipts = previous_history, previous_receipts
                raise
            self.history_revision += 1
            self.revision += 1
            return {'ok': True, 'cleared': len(previous_history), 'revision': self.revision,
                    'historyRevision': self.history_revision}
        elif action in ('history.remove', 'history.delete_file'):
            record = self._find_history(payload.get('id'))
            if action == 'history.delete_file':
                if payload.get('confirmed', payload.get('confirm')) is not True:
                    raise BridgeError('confirmation_required', 'Confirme a exclusão permanente do arquivo.', 409)
                self._history_path(record).unlink(missing_ok=True)
            self.store.history.remove(record)
            self.store.save()
            self.history_revision += 1
        elif action in ('dialog.folder', 'dialog.brave', 'library.import', 'library.export',
                        'diagnostics.export', 'diagnostics.copy', 'history.open',
                        'musicful.show', 'musicful.hide',
                        'window.minimize', 'window.maximize', 'window.close'):
            return self._host_operation(action, payload)
        else:
            raise BridgeError('unknown_action', 'Ação não disponível.', 404)
        self.revision += 1
        return {'ok': True, 'revision': self.revision}

    def _host_operation(self, action, payload):
        if self.host_dispatch is None:
            raise BridgeError('host_unavailable', 'Esta ação precisa da janela desktop.', 409)
        args = {}
        if action == 'musicful.show':
            bounds = payload.get('bounds')
            if not isinstance(bounds, dict) or set(bounds) != {'x', 'y', 'width', 'height'}:
                raise BridgeError('invalid_input', 'Área do Musicful inválida.')
            for key, value in bounds.items():
                if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 100000:
                    raise BridgeError('invalid_input', 'Área do Musicful inválida.')
                if key in ('width', 'height') and value <= 0:
                    raise BridgeError('invalid_input', 'Área do Musicful inválida.')
            args['bounds'] = dict(bounds)  # CSS client pixels; native host applies DPI.
        if action == 'library.import' and payload.get('confirmed') is not True:
            raise BridgeError('confirmation_required', 'Confirme a importação de novos prompts.', 409)
        if action == 'dialog.folder':
            args['current'] = self.store.settings.get('folder', '')
        elif action == 'dialog.brave':
            args['current'] = self.store.settings.get('brave', '')
        elif action == 'history.open':
            args = {'path': str(self._history_path(self._find_history(payload.get('id')))),
                    'folder': payload.get('folder') is True}
        elif action == 'diagnostics.copy':
            if not self.diagnostics:
                raise BridgeError('diagnostics_unavailable', 'Diagnóstico indisponível.', 409)
            args['text'] = self.diagnostics.build_report(metrics=self.metrics)
        identifier = uuid4().hex
        operation = {'id': identifier, 'status': 'pending'}
        self._operations[identifier] = operation
        for key in list(self._operations):
            if len(self._operations) <= 256:
                break
            if self._operations[key]['status'] != 'pending':
                del self._operations[key]
        if len(self._operations) > 256:
            del self._operations[identifier]
            raise BridgeError('busy', 'Aguarde os diálogos abertos terminarem.', 409)
        try:
            future = self.host_dispatch(action, args)
            if not isinstance(future, Future):
                immediate = Future()
                immediate.set_result(future)
                future = immediate
            # Future.set_result normally runs on the native UI thread. Its
            # callback only enqueues; JSON imports and persistence run on the
            # bridge/event or HTTP thread, never inside the native dialog loop.
            future.add_done_callback(lambda completed: self._host_finished.put(
                (identifier, action, completed, payload.get('confirmed') is True)))
        except Exception as error:
            operation.update(status='error', error={'code': 'host_error', 'message': redact_text(str(error))})
        return {'ok': True, 'operationId': identifier}

    def _drain_host_completions(self):
        for _ in range(256):
            try:
                identifier, action, future, confirmed = self._host_finished.get_nowait()
            except queue.Empty:
                break
            self._finish_host_operation(identifier, action, future, confirmed=confirmed)

    def _finish_host_operation(self, identifier, action, future, *, confirmed=False):
        with self.lock:
            operation = self._operations[identifier]
            try:
                value = future.result()
                result = {'ok': True}
                selected_path = value.get('path') if isinstance(value, dict) else value if isinstance(value, str) else None
                if isinstance(value, Path):
                    selected_path = str(value)
                if isinstance(selected_path, Path):
                    selected_path = str(selected_path)
                if action in ('dialog.folder', 'dialog.brave') and selected_path:
                    key = 'folder' if action == 'dialog.folder' else 'brave'
                    self.store.settings[key] = _text(selected_path, key, 4096)
                    self.store.save()
                    result['path'] = selected_path
                elif action == 'library.import' and selected_path:
                    if not confirmed:
                        result['cancelled'] = True
                    else:
                        target = Path(selected_path)
                        if target.stat().st_size > 16*1024*1024:
                            raise BridgeError('invalid_input', 'A biblioteca selecionada é grande demais.')
                        incoming = _strict_json(target.read_text(encoding='utf-8-sig'))
                        if not isinstance(incoming, list) or not incoming:
                            raise BridgeError('invalid_input', 'Selecione uma lista de prompts não vazia.')
                        items = copy.deepcopy(self.store.library)
                        ids = {item['id'] for item in items}
                        texts = {normalized_prompt(item['styles']) for item in items}
                        added = skipped = 0
                        for item in incoming:
                            validate_library([item])
                            normalized = normalized_prompt(item['styles'])
                            if item['id'] in ids or normalized in texts:
                                skipped += 1
                                continue
                            _musical_text(item['styles'])
                            items.append(copy.deepcopy(item))
                            ids.add(item['id']); texts.add(normalized)
                            added += 1
                        if added:
                            self._save_library(items)
                        result.update(added=added, skipped=skipped)
                elif action in ('library.export', 'diagnostics.export') and selected_path:
                    target = Path(selected_path).expanduser().resolve()
                    data = Path(self.store._data).resolve()
                    if target.is_relative_to(data):
                        raise BridgeError('protected_file', 'Exporte para fora dos registros internos do aplicativo.')
                    if action == 'library.export':
                        if target.suffix.casefold() != '.json':
                            raise BridgeError('invalid_input', 'Selecione um arquivo .json.')
                        write(target, self.store.library)
                    elif self.diagnostics:
                        self.diagnostics.export_report(target, metrics=self.metrics)
                    else:
                        raise BridgeError('diagnostics_unavailable', 'Diagnóstico indisponível.', 409)
                    result['path'] = str(target)
                elif action in ('dialog.folder', 'dialog.brave', 'library.import', 'library.export', 'diagnostics.export'):
                    result['cancelled'] = True
                operation.update(status='complete', result=result)
                self.revision += 1
            except Exception as error:
                LOGGER.exception('Falha na operação desktop %s.', action)
                operation.update(status='error', error={'code': getattr(error, 'code', 'operation_error'),
                                                       'message': redact_text(str(error))})

    def operation(self, identifier):
        self._drain_host_completions()
        with self.lock:
            if identifier not in self._operations:
                raise BridgeError('not_found', 'Operação não encontrada.', 404)
            return copy.deepcopy(self._operations[identifier])


class BridgeServer:
    MAX_BODY = 1024*1024

    def __init__(self, bridge, assets_dir=None, resource_root=None):
        self.bridge = bridge
        self.assets_dir = Path(assets_dir or Path(__file__).with_name('web_assets')).resolve()
        self.resource_root = Path(resource_root or ROOT).resolve()
        self.token = secrets.token_urlsafe(32)
        self.httpd = self.thread = None
        self.base_url = self.launch_url = None

    def start(self, host='127.0.0.1', port=0):
        if host != '127.0.0.1':
            raise ValueError('A ponte desktop só pode escutar em 127.0.0.1.')
        if self.httpd is not None:
            return self
        owner = self
        class Server(ThreadingHTTPServer):
            daemon_threads = True
            block_on_close = False
            def __init__(self, *args, **kwargs):
                self.slots = threading.BoundedSemaphore(16)
                super().__init__(*args, **kwargs)
            def process_request(self, request, address):
                if not self.slots.acquire(blocking=False):
                    self.shutdown_request(request)
                    return
                try:
                    super().process_request(request, address)
                except BaseException:
                    self.slots.release()
                    raise
            def process_request_thread(self, request, address):
                try:
                    super().process_request_thread(request, address)
                finally:
                    self.slots.release()
        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            def setup(self):
                super().setup()
                self.connection.settimeout(5)
            def log_message(self, *args):
                pass  # Never log bootstrap tokens, API bodies or private paths.
            def headers_for(self, status, length, content_type):
                self.send_response(status)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(length))
                self.send_header('Connection', 'close')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Referrer-Policy', 'no-referrer')
                self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; media-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
                self.end_headers()
            def send_json(self, status, data):
                body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode('utf-8')
                self.headers_for(status, len(body), 'application/json; charset=utf-8')
                self.wfile.write(body)
            def check_access(self, api=False):
                if self.headers.get('Host', '').casefold() != urlsplit(owner.base_url).netloc:
                    raise BridgeError('forbidden_host', 'Host não autorizado.', 403)
                origin = self.headers.get('Origin')
                if origin is not None and origin != owner.base_url:
                    raise BridgeError('forbidden_origin', 'Origem não autorizada.', 403)
                if api and not secrets.compare_digest(self.headers.get('Authorization', '').encode('utf-8'), ('Bearer '+owner.token).encode('ascii')):
                    raise BridgeError('unauthorized', 'Sessão desktop não autorizada.', 401)
                if self.command == 'POST' and origin != owner.base_url:
                    raise BridgeError('forbidden_origin', 'Origem não autorizada.', 403)
            def route(self):
                parsed = urlsplit(self.path)
                if parsed.scheme or parsed.netloc:
                    raise BridgeError('invalid_request', 'Destino inválido.')
                name = unquote(parsed.path)
                api = name.startswith('/api/')
                self.check_access(api)
                query = parse_qs(parsed.query)
                def number(key, default):
                    try:
                        return int(query.get(key, [default])[0])
                    except ValueError:
                        raise BridgeError('invalid_input', 'Paginação inválida.')
                if self.command == 'GET' and api:
                    if name == '/api/state': result = owner.bridge.state()
                    elif name == '/api/library':
                        result = owner.bridge.library(offset=number('offset', 0), limit=number('limit', 5000),
                            category=query.get('category', [''])[0], q=query.get('q', [''])[0],
                            favorite=query.get('favorite', ['false'])[0] == 'true')
                    elif name == '/api/history': result = owner.bridge.history(offset=number('offset', 0), limit=number('limit', 100))
                    elif name == '/api/diagnostics': result = owner.bridge.diagnostic_records(level=query.get('level', ['Todos'])[0], q=query.get('q', [''])[0])
                    elif name.startswith('/api/operations/'): result = owner.bridge.operation(name.rsplit('/', 1)[1])
                    elif name.startswith('/api/media/'):
                        target = owner.bridge.media_path(name.rsplit('/', 1)[1])
                        self.send_file(target)
                        return
                    else: raise BridgeError('not_found', 'Recurso não encontrado.', 404)
                    self.send_json(200, result)
                elif self.command == 'POST' and name == '/api/action':
                    if self.headers.get('Transfer-Encoding'):
                        raise BridgeError('invalid_request', 'Formato de envio não suportado.')
                    if self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
                        raise BridgeError('invalid_request', 'Envie application/json.', 415)
                    try: length = int(self.headers.get('Content-Length', '0'))
                    except ValueError: raise BridgeError('invalid_request', 'Tamanho inválido.')
                    if not 0 < length <= owner.MAX_BODY:
                        raise BridgeError('body_too_large', 'Solicitação vazia ou grande demais.', 413)
                    try: value = _strict_json(self.rfile.read(length).decode('utf-8'))
                    except (UnicodeError, ValueError): raise BridgeError('invalid_json', 'JSON inválido.')
                    if not isinstance(value, dict): raise BridgeError('invalid_input', 'Solicitação inválida.')
                    result = owner.bridge.dispatch(value.get('action'), value.get('payload', {}), value.get('requestId'))
                    self.send_json(202 if 'operationId' in result else 200, result)
                elif self.command == 'GET' and not api:
                    self.send_file(owner.static_path(name))
                else:
                    raise BridgeError('not_found', 'Recurso não encontrado.', 404)
            def send_file(self, target):
                # No arbitrary filesystem path is accepted: only resolved static
                # allowlists or a known history audio ID can reach this method.
                if target == owner.assets_dir/'index.html':
                    content = target.read_bytes()
                    with owner.bridge.lock:
                        theme = owner.bridge._effective_theme()
                    attribute = ('data-theme="'+theme+'"').encode('ascii')
                    content = content.replace(b'data-theme="dark"', attribute, 1).replace(b'data-theme="light"', attribute, 1)
                    self.headers_for(200, len(content), 'text/html; charset=utf-8')
                    self.wfile.write(content)
                    return
                with target.open('rb') as stream:
                    size = target.stat().st_size
                    self.headers_for(200, size, mimetypes.guess_type(target.name)[0] or 'application/octet-stream')
                    for chunk in iter(lambda: stream.read(256*1024), b''):
                        self.wfile.write(chunk)
            def handle_request(self):
                try:
                    self.route()
                except BridgeError as error:
                    self.send_json(error.status, {'error': {'code': error.code, 'message': redact_text(str(error))}})
                except (ValueError, TypeError) as error:
                    self.send_json(400, {'error': {'code': 'invalid_input', 'message': redact_text(str(error))}})
                except (BrokenPipeError, ConnectionResetError):
                    pass
                except Exception as error:
                    LOGGER.exception('Falha na API desktop.')
                    code = 'storage_conflict' if type(error).__name__ == 'StorageConflictError' else 'operation_error'
                    self.send_json(409 if code == 'storage_conflict' else 500,
                                   {'error': {'code': code, 'message': redact_text(str(error))}})
            do_GET = do_POST = handle_request
            def do_OPTIONS(self):
                self.send_json(403, {'error': {'code': 'forbidden_origin', 'message': 'CORS não é permitido.'}})
        self.httpd = Server((host, port), Handler)
        self.base_url = f'http://127.0.0.1:{self.httpd.server_port}'
        self.launch_url = self.base_url+'/#token='+self.token
        self.bridge.start()
        self.thread = threading.Thread(target=self.httpd.serve_forever, name='musicfull-loopback', daemon=True)
        self.thread.start()
        return self

    def static_path(self, name):
        if '\\' in name or '\x00' in name or '..' in Path(name).parts:
            raise BridgeError('not_found', 'Recurso não encontrado.', 404)
        if name.startswith('/assets/'):
            base = self.resource_root/'assets'
            target = (base/name[len('/assets/'):]).resolve()
            if target.suffix.casefold() not in ('.png', '.jpg', '.jpeg', '.webp', '.ico', '.svg', '.woff', '.woff2', '.ttf'):
                raise BridgeError('not_found', 'Recurso não encontrado.', 404)
        else:
            base = self.assets_dir
            target = (base/(name.lstrip('/') or 'index.html')).resolve()
            if target.suffix.casefold() not in ('.html', '.css', '.js', '.png', '.jpg', '.ico', '.svg', '.woff', '.woff2'):
                raise BridgeError('not_found', 'Recurso não encontrado.', 404)
        if not target.is_relative_to(base.resolve()) or not target.is_file():
            raise BridgeError('not_found', 'Recurso não encontrado.', 404)
        return target

    def close(self):
        self.bridge.begin_close()
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(timeout=2)
        self.bridge.close()
