"""Private, bounded diagnostic logging and one-file support reports.

Only the explicitly supplied directory is used. Reports inspect two known
execution journals through allowlists, never browser data or user libraries.
"""
from collections import deque
import copy
from datetime import datetime, timezone
import importlib.metadata
import json
import logging
import math
import os
from pathlib import Path
import platform
import re
import sys
import tempfile
import threading
import traceback as traceback_module
from urllib.parse import urlsplit, urlunsplit

from .version import APP_VERSION, BUILD_ID


REDACTED = '[OCULTO]'
MAX_TEXT = 4000
MAX_DETAILS = 32000
LEVELS = {'DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'}
SECRET_KEYS = {
    'password', 'passwd', 'pwd', 'senha', 'token', 'accesstoken', 'refreshtoken',
    'idtoken', 'apikey', 'secret', 'clientsecret', 'secretkey', 'privatekey',
    'authorization', 'proxyauthorization', 'cookie', 'cookies', 'setcookie',
    'session', 'sessions', 'sessionid', 'sessionkey', 'credentials', 'credential',
}
OMITTED_KEYS = {'browserprofile', 'profile', 'sessions', 'settings', 'library', 'history', 'pool'}
METRIC_KEYS = {
    'generated', 'downloaded', 'pending', 'failures', 'target', 'quantity',
    'requested_quantity', 'selected_category', 'selected_variation',
    'selected_prompt_id', 'running_music', 'busy',
}
PROMPT_KEYS = {
    'prompt', 'styles', 'description', 'expected', 'actual', 'observed',
    'expectedprompt', 'actualprompt', 'observedprompt', 'expectedtext',
    'actualtext', 'observedtext', 'songdescription', 'applied',
}
_URL = re.compile(r'(?i)\b(?:https?|wss?|ftp)://[^\s<>"\']+')
_HEADERS = re.compile(r'(?im)(\b(?:Authorization|Proxy-Authorization|Cookie|Set-Cookie)\s*[:=]\s*)[^\r\n]*')
_ASSIGNMENT = re.compile(
    r'(?<![A-Za-z0-9_.-])(?:"(?P<double>[^"\r\n]{1,160})"|'
    r"'(?P<single>[^'\r\n]{1,160})'|(?P<bare>[A-Za-z_][A-Za-z0-9_.-]{0,159}))"
    r'\s*[:=]\s*'
)
_NEXT_ASSIGNMENT = re.compile(r'\s+(?:"[^"\r\n]{1,160}"|\'[^\'\r\n]{1,160}\'|[A-Za-z_][A-Za-z0-9_.-]{0,159})\s*[:=]')


def _key(value):
    return re.sub(r'[^a-z0-9]', '', str(value).casefold())


def _is_secret_key(key):
    return (key in SECRET_KEYS
            or any(word in key for word in ('password', 'token', 'cookie', 'credential'))
            or any(key.endswith(ending) for ending in ('apikey', 'clientsecret', 'privatekey', 'secretkey')))


def _quoted_end(text, start):
    """Return the end of a quoted literal, without interpreting its contents."""
    quote = text[start]
    index = start + 1
    while index < len(text):
        if text[index] == '\\':
            index += 2
        elif text[index] == quote:
            return index + 1
        else:
            index += 1
    return len(text)  # A malformed secret literal is redacted through the end.


def _secret_value_end(text, start):
    """Find one scalar or balanced container; malformed containers fail closed."""
    if start >= len(text):
        return start
    if text.startswith(REDACTED, start):
        return start + len(REDACTED)
    literal = re.match(r'(?i)[rubf]{0,2}(["\'])', text[start:start + 3])
    if literal:
        return _quoted_end(text, start + literal.end() - 1)
    if text[start] in '[{':
        stack = [text[start]]
        index = start + 1
        while index < len(text):
            char = text[index]
            if char in '\"\'':
                index = _quoted_end(text, index)
                continue
            if char in '[{':
                stack.append(char)
                if len(stack) > 128:
                    return len(text)
            elif char in ']}':
                if (stack[-1], char) not in (('[', ']'), ('{', '}')):
                    return len(text)
                stack.pop()
                if not stack:
                    return index + 1
            index += 1
        return len(text)
    index = start
    while index < len(text):
        if text[index] in '\r\n,;&}]\"\'':
            break
        if text[index].isspace() and _NEXT_ASSIGNMENT.match(text, index):
            break
        index += 1
    return index


def _redact_assignments(text):
    """Hide the complete value of secret fields in prose, JSON and repr text."""
    result, cursor = [], 0
    for match in _ASSIGNMENT.finditer(text):
        if match.start() < cursor:
            continue
        name = match.group('double') or match.group('single') or match.group('bare')
        if not _is_secret_key(_key(name)):
            continue
        start = match.end()
        end = _secret_value_end(text, start)
        if end == start:
            continue
        # Preserve JSON/Python dictionary quoting where it exists. Bare prose
        # keeps a bare marker so redaction is stable when a log is reopened.
        quote = '"' if match.group('double') is not None else "'" if match.group('single') is not None else ''
        literal = re.match(r'(?i)[rubf]{0,2}(["\'])', text[start:start + 3])
        if not quote and literal:
            quote = literal.group(1)
        result.append(text[cursor:start])
        result.append(quote + REDACTED + quote)
        cursor = end
    result.append(text[cursor:])
    return ''.join(result)


def _private_roots():
    roots = []
    for name, marker in (('LOCALAPPDATA', '%LOCALAPPDATA%'), ('APPDATA', '%APPDATA%'),
                         ('USERPROFILE', '%USERPROFILE%'), ('HOME', '%USERPROFILE%')):
        value = os.getenv(name)
        if value and len(value) > 3:
            roots.append((value.rstrip('\\/'), marker))
    try:
        home = str(Path.home())
        if len(home) > 3:
            roots.append((home.rstrip('\\/'), '%USERPROFILE%'))
    except (OSError, RuntimeError):
        pass
    return sorted(roots, key=lambda pair: len(pair[0]), reverse=True)


def _redact_url(match):
    url = match.group(0)
    trailing = ''
    while url and url[-1] in ').,;]':
        trailing = url[-1] + trailing
        url = url[:-1]
    try:
        parsed = urlsplit(url)
        # Discard userinfo entirely, along with every query and fragment.
        netloc = parsed.netloc.rsplit('@', 1)[-1]
        path = re.sub(r'(?i)(/(?:token|password|secret|session|api[_-]?key)/)[^/]+',
                      lambda item: item.group(1) + REDACTED, parsed.path)
        return urlunsplit((parsed.scheme, netloc, path, '', '')) + trailing
    except ValueError:
        return '[URL OCULTA]' + trailing


def redact_text(value):
    """Remove credentials, URL parameters and personal home-directory paths."""
    try:
        text = str(value)
    except Exception:
        return '[valor ilegível]'
    text = re.sub(r'-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----.*?-----END (?:[A-Z]+ )?PRIVATE KEY-----',
                  '[CHAVE PRIVADA OCULTA]', text, flags=re.DOTALL)
    text = _HEADERS.sub(lambda match: match.group(1) + REDACTED, text)
    text = _URL.sub(_redact_url, text)
    text = re.sub(r'(/[A-Za-z0-9_./%:-]+)[?#][^\s<>"\']+', lambda match: match.group(1), text)
    text = _redact_assignments(text)
    text = re.sub(r'(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+',
                  lambda match: match.group(1) + ' ' + REDACTED, text)
    text = re.sub(r'\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{16,}|'
                  r'github_pat_[A-Za-z0-9_]{16,}|AKIA[A-Z0-9]{16}|'
                  r'eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b', REDACTED, text)
    for root, marker in _private_roots():
        for variant in {root, root.replace('\\', '/'), root.replace('\\', '\\\\')}:
            text = re.sub(re.escape(variant), lambda match: marker, text, flags=re.IGNORECASE)
    # Also redact paths originating from a friend's Windows installation.
    home = r'[A-Za-z]:[\\/]+Users[\\/]+[^\\/\r\n"<>|:*?]+'
    text = re.sub(r'(?i)' + home + r'[\\/]+AppData[\\/]+Local\b', '%LOCALAPPDATA%', text)
    text = re.sub(r'(?i)' + home + r'[\\/]+AppData[\\/]+Roaming\b', '%APPDATA%', text)
    text = re.sub(r'(?i)' + home, '%USERPROFILE%', text)
    text = re.sub(r'/(?:home|Users)/[^/\s"\']+', '%USERPROFILE%', text)
    return text.encode('utf-8', errors='backslashreplace').decode('utf-8')


def _bounded(value, limit):
    text = redact_text(value)
    if len(text) <= limit:
        return text
    return text[:limit] + f' … [truncado; {len(text)} caracteres após redação]'


def _prompt_text(text, limit=MAX_TEXT):
    safe = redact_text(text)
    shown = safe[:max(0, limit)]
    return {'text': shown, 'repr': repr(shown), 'length': len(text),
            'utf16_units': len(text.encode('utf-16-le', errors='surrogatepass')) // 2,
            'truncated': len(safe) > len(shown)}


def sanitize_details(value):
    """Return bounded JSON-safe details; mismatch strings retain repr and size.

    The expected/actual/observed/prompt/styles fields receive text metadata so
    spaces and line breaks remain distinguishable in a shared support report.
    """
    budget = [MAX_DETAILS]

    def clean(item, depth=0, field=''):
        if depth > 6 or budget[0] <= 0:
            return '[detalhes adicionais omitidos]'
        key = _key(field)
        if _is_secret_key(key):
            return REDACTED
        if key in OMITTED_KEYS:
            return '[conteúdo pessoal omitido]'
        if item is None or isinstance(item, bool):
            return item
        if isinstance(item, int):
            return item if item.bit_length() < 256 else '[inteiro excessivo omitido]'
        if isinstance(item, float):
            return item if math.isfinite(item) else str(item)
        if isinstance(item, str):
            limit = min(MAX_TEXT, max(0, budget[0] // 2))
            if key in PROMPT_KEYS:
                result = _prompt_text(item, limit)
                budget[0] -= len(result['text']) + len(result['repr'])
                return result
            result = _bounded(item, limit)
            budget[0] -= len(result)
            return result
        if isinstance(item, dict):
            if (isinstance(item.get('text'), str) and isinstance(item.get('repr'), str)
                    and all(isinstance(item.get(name), int) and not isinstance(item[name], bool)
                            for name in ('length', 'utf16_units'))
                    and isinstance(item.get('truncated'), bool)):
                result = _prompt_text(item['text'], min(MAX_TEXT, max(0, budget[0] // 2)))
                result['length'], result['utf16_units'] = item['length'], item['utf16_units']
                result['truncated'] = item['truncated'] or result['truncated']
                budget[0] -= len(result['text']) + len(result['repr'])
                return result
            result = {}
            for index, (name, child) in enumerate(item.items()):
                if index >= 32:
                    result['…'] = f'{len(item) - index} campos omitidos'
                    break
                name = _bounded(name, 160)
                result[name] = clean(child, depth + 1, name)
            return result
        if isinstance(item, (list, tuple, set, frozenset)):
            values = list(item)
            result = [clean(child, depth + 1) for child in values[:32]]
            if len(values) > 32:
                result.append(f'[{len(values) - 32} itens omitidos]')
            return result
        return clean(str(item), depth + 1, field)

    return clean(value if value is not None else {})


def environment_info():
    """Collect app/runtime versions, without hostname, serial or account data."""
    system = platform.system()
    os_name, build = system, None
    reported_version, version_source = None, None
    if system == 'Windows':
        try:
            version = sys.getwindowsversion()
            major, minor, build = version.major, version.minor, version.build
            reported = (major, minor, build)
            actual = getattr(version, 'platform_version', None)
            # Python supplies platform_version for logging the OS rather than
            # the version emulated by compatibility settings. It is used only
            # in this report, never to enable, disable or gate app features.
            if (isinstance(actual, tuple) and len(actual) == 3
                    and all(type(number) is int and number >= 0 for number in actual)
                    and actual[0] > 0):
                major, minor, build = actual
                version_source = 'sys.getwindowsversion().platform_version'
                if actual != reported:
                    reported_version = '.'.join(str(number) for number in reported)
            else:
                version_source = 'sys.getwindowsversion() — campos reportados'
        except (AttributeError, OSError):
            release, version_text, _, _ = platform.win32_ver()
            numbers = [int(value) for value in re.findall(r'\d+', version_text)[:3]]
            major, minor, build = (numbers + [0, 0, 0])[:3]
            version_source = 'platform.win32_ver()'
            if not numbers:
                major = 10 if release in ('10', '11') else 0
        if major >= 10:
            os_name = 'Windows 11' if build >= 22000 else 'Windows 10'
        else:
            os_name = f'Windows {major}.{minor}'
    dependencies = {}
    for package in ('customtkinter', 'playwright', 'Pillow', 'imageio-ffmpeg', 'pyinstaller'):
        try:
            dependencies[package] = importlib.metadata.version(package)
        except (importlib.metadata.PackageNotFoundError, OSError, ValueError):
            dependencies[package] = 'não disponível'
    result = {'app_version': APP_VERSION, 'build_id': BUILD_ID,
            'distribution': 'EXE / PyInstaller' if getattr(sys, 'frozen', False) else 'Python',
            'os': os_name, 'operating_system': os_name,
            'windows_build': str(build) if build is not None else 'não se aplica',
            'architecture': f'{64 if sys.maxsize > 2 ** 32 else 32} bits / {platform.machine()}',
            'python': platform.python_version(), 'python_implementation': platform.python_implementation(),
            'dependencies': dependencies}
    if version_source:
        result['windows_version_source'] = version_source
    if reported_version:
        result['reported_version'] = reported_version
    return result


class _DiagnosticHandler(logging.Handler):
    def __init__(self, owner):
        super().__init__(logging.INFO)
        self.owner = owner
        self.lock = owner._lock

    def emit(self, record):
        try:
            self.owner._capture(record)
        except Exception as error:
            # Diagnostic failures must never change the generation's outcome.
            self.owner._set_persistence_error(error)


class DiagnosticLog:
    """Thread-safe memory log with rotating JSONL and an explicit data folder."""

    def __init__(self, directory, *, max_bytes=1_000_000, backup_count=3, max_records=2000):
        if max_bytes < 128 or backup_count < 1 or max_records < 1:
            raise ValueError('Limites inválidos para os registros de diagnóstico.')
        self.directory = Path(directory)
        self.path = self.directory / 'diagnostics.jsonl'
        self.max_bytes, self.backup_count = max_bytes, backup_count
        self._records = deque(maxlen=max_records)
        self._lock = threading.RLock()
        self._revision = 0
        self._persistence_error = None
        self._closed = False
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            self._load_history()
        except (OSError, ValueError) as error:
            self._set_persistence_error(error)
        self.logger = logging.getLogger('musicfull')
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False
        self._handler = _DiagnosticHandler(self)
        self.logger.addHandler(self._handler)

    @property
    def revision(self):
        with self._lock:
            return self._revision

    @property
    def persistence_error(self):
        with self._lock:
            return self._persistence_error

    def _set_persistence_error(self, error):
        with self._lock:
            message = _bounded(f'{type(error).__name__}: {error}', 1200)
            if message != self._persistence_error:
                self._persistence_error = message
                self._revision += 1

    def _load_history(self):
        invalid = 0
        files = [self.path.with_name(f'{self.path.name}.{number}')
                 for number in range(self.backup_count, 0, -1)] + [self.path]
        for path in files:
            if not path.exists():
                continue
            if path.is_symlink():
                invalid += 1
                continue
            with path.open('rb') as source:
                maximum = max(self.max_bytes * 2, 1_000_000)
                size = source.seek(0, os.SEEK_END)
                source.seek(max(0, size - maximum))
                if size > maximum:
                    source.readline()  # Ignore a partial first line of a large file.
                for line in source:
                    try:
                        if len(line) > 1_000_000:
                            raise ValueError('Registro excessivo.')
                        item = json.loads(line.decode('utf-8'))
                        required = ('timestamp', 'level', 'source', 'message', 'traceback')
                        if (not isinstance(item, dict) or not all(isinstance(item.get(key), str) for key in required)
                                or item['level'] not in LEVELS or not isinstance(item.get('details'), (dict, list))):
                            raise ValueError('Registro de diagnóstico inválido.')
                        self._records.append({
                            'timestamp': _bounded(item['timestamp'], 80),
                            'level': item['level'], 'source': _bounded(item['source'], 300),
                            'message': _bounded(item['message'], 16000),
                            'details': sanitize_details(item['details']),
                            'traceback': _bounded(item['traceback'], 32000),
                        })
                        self._revision += 1
                    except (ValueError, UnicodeError, TypeError):
                        invalid += 1
        if invalid:
            self._records.append({'timestamp': datetime.now().astimezone().isoformat(timespec='milliseconds'),
                                  'level': 'WARNING', 'source': 'musicfull.diagnostics',
                                  'message': f'{invalid} registro(s) de diagnóstico inválido(s) ignorado(s).',
                                  'details': {}, 'traceback': ''})
            self._revision += 1

    def _capture(self, record):
        with self._lock:
            if self._closed:
                return
            try:
                message = record.getMessage()
            except Exception:
                message = '[mensagem de log inválida]'
            trace = ''
            if record.exc_info:
                trace = ''.join(traceback_module.format_exception(*record.exc_info))
            elif record.exc_text:
                trace = record.exc_text
            details = getattr(record, 'details', getattr(record, 'diagnostic_details', {}))
            item = {
                'timestamp': datetime.fromtimestamp(record.created, timezone.utc).astimezone().isoformat(timespec='milliseconds'),
                'level': record.levelname if record.levelname in LEVELS else 'INFO',
                'source': _bounded(getattr(record, 'source', record.name), 300),
                'message': _bounded(message, 16000),
                'details': sanitize_details(details),
                'traceback': _bounded(trace, 32000),
            }
            self._records.append(item)
            self._revision += 1
            try:
                self._persist(item)
                self._persistence_error = None
            except (OSError, ValueError, TypeError) as error:
                self._set_persistence_error(error)

    def _persist(self, item):
        self.directory.mkdir(parents=True, exist_ok=True)
        data = (json.dumps(item, ensure_ascii=False, allow_nan=False) + '\n').encode('utf-8')
        size = self.path.stat().st_size if self.path.exists() else 0
        if size and size + len(data) > self.max_bytes:
            for number in range(self.backup_count - 1, 0, -1):
                older = self.path.with_name(f'{self.path.name}.{number}')
                if older.exists():
                    older.replace(self.path.with_name(f'{self.path.name}.{number + 1}'))
            self.path.replace(self.path.with_name(f'{self.path.name}.1'))
        # Opening for each record flushes the line and avoids stale Windows
        # handles across rotation/export/shutdown. This method runs under lock.
        with self.path.open('a+b') as output:
            if output.tell():
                output.seek(-1, os.SEEK_END)
                if output.read(1) != b'\n':
                    output.write(b'\n')
            output.write(data)
            output.flush()

    def snapshot(self, level='Todos', query=''):
        aliases = {'todos': None, 'all': None, '': None, 'informações': {'INFO'},
                   'informacoes': {'INFO'}, 'avisos': {'WARNING'}, 'aviso': {'WARNING'},
                   'erros': {'ERROR', 'CRITICAL'}, 'erro': {'ERROR', 'CRITICAL'},
                   'somente erros': {'ERROR', 'CRITICAL'},
                   'avisos e erros': {'WARNING', 'ERROR', 'CRITICAL'}}
        requested = str(level or '').casefold()
        selected = aliases.get(requested, {str(level).upper()})
        search = str(query or '').casefold()
        with self._lock:
            records = copy.deepcopy(list(self._records))
        return [item for item in records
                if (selected is None or item['level'] in selected)
                and (not search or search in json.dumps(item, ensure_ascii=False).casefold())]

    @staticmethod
    def _render_records(records):
        lines = []
        for item in records:
            try:
                stamp = datetime.fromisoformat(item['timestamp']).strftime('%d/%m/%Y %H:%M:%S.%f')[:-3]
            except ValueError:
                stamp = item['timestamp']
            lines.append(f'[{stamp}] [{item["level"]}] {item["source"]}\n{item["message"]}')
            if item['details']:
                lines.append('Detalhes:\n' + json.dumps(item['details'], ensure_ascii=False, indent=2))
            if item['traceback']:
                lines.append('Rastreamento da exceção:\n' + item['traceback'].rstrip())
            lines.append('')
        return '\n'.join(lines).rstrip() or 'Nenhum registro de diagnóstico.'

    def render(self, level='Todos', query='', *, limit=300):
        records = self.snapshot(level, query)
        shown = records[-limit:] if limit and limit > 0 else records
        text = self._render_records(shown)
        if len(shown) < len(records):
            text = f'Mostrando os últimos {len(shown)} de {len(records)} registros. O relatório inclui todos os registros retidos.\n\n' + text
        return text

    @staticmethod
    def _ids(value):
        if not isinstance(value, list):
            return {'status': 'tipo inválido'}
        return {'count': len(value), 'ids': [_bounded(item, 160) for item in value[-50:]
                                           if isinstance(item, (str, int)) and not isinstance(item, bool)]}

    @staticmethod
    def _prompt_summary(value):
        if isinstance(value, str):
            return _prompt_text(value)
        if not isinstance(value, dict):
            return {'status': 'tipo inválido'}
        result = {key: _bounded(value[key], 300) for key in ('id', 'source_id', 'name', 'category', 'subcategory')
                  if isinstance(value.get(key), str)}
        for key in ('styles', 'prompt'):
            if isinstance(value.get(key), str):
                result[key] = _prompt_text(value[key])
        return result

    def _journal_summary(self, filename):
        path = self.directory / filename
        try:
            if not path.exists():
                return {'status': 'ausente'}
            if path.is_symlink() or path.resolve().parent != self.directory.resolve():
                return {'status': 'omitido; caminho não permitido'}
            if path.stat().st_size > 16_000_000:
                return {'status': 'omitido; arquivo excede o limite de leitura'}
            data = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                return {'status': 'inválido; esperado objeto JSON'}
        except (OSError, ValueError, UnicodeError) as error:
            return {'status': 'erro de leitura', 'error': _bounded(f'{type(error).__name__}: {error}', 1200)}
        result = {'status': 'ok'}
        for key in ('state', 'mode', 'folder', 'started_at', 'stopped_at', 'created_at', 'finished_at'):
            if isinstance(data.get(key), str):
                result[key] = _bounded(data[key], 600)
        for key in ('quantity', 'completed_before', 'failures', 'expected'):
            if isinstance(data.get(key), int) and not isinstance(data[key], bool):
                result[key] = data[key]
        if isinstance(data.get('instrumental'), bool):
            result['instrumental'] = data['instrumental']
        for key in ('tracks', 'generated_ids'):
            if key in data:
                result[key] = self._ids(data[key])
        if 'before' in data:
            result['before_count'] = len(data['before']) if isinstance(data['before'], list) else 'tipo inválido'
        if 'saved' in data:
            saved = data['saved']
            result['saved'] = ({'count': len(saved), 'track_ids': [_bounded(item['track_id'], 160)
                                for item in saved[-50:] if isinstance(item, dict)
                                and isinstance(item.get('track_id'), (str, int))]}
                               if isinstance(saved, list) else {'status': 'tipo inválido'})
        if 'prompt' in data:
            result['prompt'] = self._prompt_summary(data['prompt'])
        plan = data.get('plan')
        if isinstance(plan, dict):
            result['plan'] = {}
            if isinstance(plan.get('random'), bool):
                result['plan']['random'] = plan['random']
            if 'prompt' in plan:
                result['plan']['prompt'] = self._prompt_summary(plan['prompt'])
            if isinstance(plan.get('pool'), list):
                result['plan']['pool_count'] = len(plan['pool'])
        metadata = data.get('metadata')
        if isinstance(metadata, dict):
            result['metadata'] = {}
            if isinstance(metadata.get('folder'), str):
                result['metadata']['folder'] = _bounded(metadata['folder'], 600)
            for key in ('quantity', 'completed_before'):
                if isinstance(metadata.get(key), int) and not isinstance(metadata[key], bool):
                    result['metadata'][key] = metadata[key]
            if 'record' in metadata:
                result['metadata']['record'] = self._prompt_summary(metadata['record'])
        return result

    def build_report(self, metrics=None):
        records = self.snapshot()
        info = environment_info()
        metrics = {key: value for key, value in (metrics or {}).items()
                   if key in METRIC_KEYS} if isinstance(metrics, dict) else {}
        lines = ['MUSICFULL BOT — RELATÓRIO DE DIAGNÓSTICO',
                 f'Versão: {APP_VERSION} | Build: {BUILD_ID}',
                 'Gerado em: ' + datetime.now().astimezone().isoformat(timespec='seconds'),
                 '', 'AMBIENTE', json.dumps(info, ensure_ascii=False, indent=2),
                 '', 'MÉTRICAS DA SESSÃO', json.dumps(sanitize_details(metrics or {}), ensure_ascii=False, indent=2),
                 '', 'EXECUÇÃO — RESUMO PERMITIDO',
                 json.dumps(self._journal_summary('execution.json'), ensure_ascii=False, indent=2),
                 '', 'LOTE PENDENTE — RESUMO PERMITIDO',
                 json.dumps(self._journal_summary('pending_generation.json'), ensure_ascii=False, indent=2),
                 '', 'PERSISTÊNCIA DOS LOGS', self.persistence_error or 'Disponível.',
                 '', f'ÚLTIMOS REGISTROS ({len(records)})', self._render_records(records),
                 '', 'PRIVACIDADE',
                 'Senhas, tokens, cookies, parâmetros de URL e caminhos pessoais foram ocultados.',
                 'Perfil do navegador, sessões, configurações, biblioteca e histórico completos não foram incluídos.']
        return '\n'.join(lines) + '\n'

    def export_report(self, path, metrics=None):
        """Atomically publish one self-contained UTF-8 text support report."""
        target = Path(path)
        if target.suffix.casefold() != '.txt':
            raise ValueError('O relatório de diagnóstico deve ser salvo em um arquivo .txt.')
        protected = [self.path] + [self.directory / name for name in (
            'execution.json', 'pending_generation.json', 'settings.json', 'library.json',
            'history.json', 'history_receipts.json', 'library_packs.json', 'musicfull.log')]
        protected += [self.path.with_name(f'{self.path.name}.{number}') for number in range(1, self.backup_count + 1)]
        if (target.resolve() in {item.resolve() for item in protected}
                or any(target.resolve().is_relative_to((self.directory / name).resolve())
                       for name in ('browser-profile', 'browser-profiles', 'ui-profile',
                                    'webview-profile', 'stopped_batches'))):
            raise ValueError('Escolha um arquivo novo para o relatório, fora dos registros internos.')
        report = self.build_report(metrics)
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix='.musicfull-report-', suffix='.tmp', dir=target.parent)
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as output:
                output.write(report)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return target

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self.logger.removeHandler(self._handler)
        self._handler.flush()
        self._handler.close()

    def __enter__(self):
        return self

    def __exit__(self, *error):
        self.close()
