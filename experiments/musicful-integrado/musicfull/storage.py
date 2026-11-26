import json
import copy
import hashlib
import os
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent.parent))
# This edition is a reversible local experiment. Production AppData and its
# browser sessions, receipts and settings are never loaded or modified here.
DATA = ROOT / 'dados-teste'
PROMPT_PACK_ID = 'dropbot-2800-v1'
PROMPT_PACK_FILE = 'prompt_pack_2800.json'
_LOCKS = {}
_LOCKS_GUARD = threading.Lock()


class StorageConflictError(RuntimeError):
    """A stale application must not overwrite newer user data."""


class StorageBusyError(RuntimeError):
    """Another process is currently publishing the shared data."""


class StorageCorruptionError(ValueError):
    """Invalid saved data is preserved for explicit recovery."""


def read(path, default):
    path = Path(path)
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return default
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise StorageCorruptionError(f'O arquivo {path.name} está inválido. Os dados foram preservados; restaure uma cópia válida.') from error


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(value, ensure_ascii=False, indent=2).encode('utf-8')
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f'.{path.name}-', suffix='.tmp', delete=False) as output:
            temporary = Path(output.name)
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        deadline = time.monotonic() + 1
        while True:
            try:
                temporary.replace(path)
                break
            except PermissionError as error:
                # Concurrent Windows renames/readers can briefly hold the
                # destination. Retry only publication, never an app operation.
                if os.name != 'nt' or getattr(error, 'winerror', None) not in (5, 32, 33) or time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _file_hash(path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def _snapshot(path, default):
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return default, None
    try:
        value = json.loads(content.decode('utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise StorageCorruptionError(f'O arquivo {path.name} está inválido. Os dados foram preservados; restaure uma cópia válida.') from error
    return value, hashlib.sha256(content).hexdigest()


@contextmanager
def data_lock(directory, timeout=5):
    """Serialize Store transactions across threads and desktop instances."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    key = os.path.normcase(str(directory.resolve()))
    with _LOCKS_GUARD:
        thread_lock = _LOCKS.setdefault(key, threading.Lock())
    deadline = time.monotonic() + timeout
    if not thread_lock.acquire(timeout=timeout):
        raise StorageBusyError('Os dados estão sendo atualizados em outra instância. Aguarde e tente novamente.')
    locked = False
    try:
        with (directory / '.storage.lock').open('a+b') as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b'\0')
                handle.flush()
            while not locked:
                try:
                    handle.seek(0)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                except OSError as error:
                    if time.monotonic() >= deadline:
                        raise StorageBusyError('Os dados estão sendo atualizados em outra instância. Aguarde e tente novamente.') from error
                    time.sleep(min(0.05, max(0, deadline - time.monotonic())))
            try:
                yield
            finally:
                handle.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        thread_lock.release()


def validate_library(items):
    if not isinstance(items, list) or not items:
        raise ValueError('A biblioteca deve ser uma lista não vazia.')
    ids, texts = set(), set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError('Cada prompt deve ser um objeto.')
        for key in ('id', 'name', 'category', 'styles'):
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise ValueError(f'Campo inválido: {key}')
        text = normalized_prompt(item['styles'])
        if item['id'] in ids or text in texts:
            raise ValueError('Identificador ou prompt duplicado.')
        if not isinstance(item.get('tags', []), list):
            raise ValueError('Etiquetas devem ser uma lista.')
        ids.add(item['id'])
        texts.add(text)
    return items


def normalized_prompt(text):
    return ' '.join(text.strip().rstrip(',').split()).casefold()


def load_prompt_pack():
    """Validate the bundled additions without limiting the 29 legacy prompts."""
    items = validate_library(read(ROOT / PROMPT_PACK_FILE, []))
    if len(items) != 2800:
        raise ValueError('O pacote DropBot deve conter exatamente 2800 prompts.')
    source_ids = set()
    for item in items:
        source_id = item.get('source_id')
        if (not isinstance(source_id, str) or not source_id.strip()
                or source_id in source_ids
                or item['id'] != 'dropbot-' + source_id
                or item.get('source') != PROMPT_PACK_ID):
            raise ValueError('Identificação inválida no pacote DropBot.')
        if not isinstance(item.get('subcategory'), str) or not item['subcategory'].strip():
            raise ValueError('Subcategoria inválida no pacote DropBot.')
        if item.get('favorite') is not False:
            raise ValueError('O pacote inicial deve ter favorite=false.')
        if not all(isinstance(tag, str) for tag in item.get('tags', [])):
            raise ValueError('Etiquetas inválidas no pacote DropBot.')
        try:
            units = len(item['styles'].encode('utf-16-le')) // 2
        except UnicodeEncodeError as error:
            raise ValueError('Caracteres inválidos no pacote DropBot.') from error
        if len(item['styles']) > 200 or units > 200:
            raise ValueError('Cada prompt do pacote DropBot deve ter até 200 caracteres UTF-16.')
        source_ids.add(source_id)
    return items


def load_default_library(*, legacy_catalog=False):
    """Load the current studio catalog or explicit historical migration data."""
    if not legacy_catalog:
        from .catalog import load_catalog, load_extra_pack, RETIRED_CATEGORIES
        return validate_library([p for p in load_catalog() if p['category'] not in RETIRED_CATEGORIES]
                                + load_extra_pack())
    legacy = validate_library(read(ROOT / 'presets.json', []))
    if len(legacy) != 29:
        raise ValueError('A biblioteca original deve conter exatamente 29 prompts.')
    return validate_library(legacy + load_prompt_pack())


def backup_library(path, pack_id=PROMPT_PACK_ID):
    """Keep the first pre-update library byte for byte; never replace it."""
    backup = path.with_name(f'library.before-{pack_id}.json')
    if backup.exists() or backup.is_symlink():
        if not backup.is_file() or backup.is_symlink():
            raise StorageCorruptionError(f'A cópia {backup.name} não é um arquivo de biblioteca válido. A biblioteca atual foi preservada.')
        validate_library(read(backup, []))
        return
    # Publish only complete bytes. A hard link provides an atomic, exclusive
    # destination name, preserving an existing backup even under a race.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='library-backup-',
                                         suffix='.tmp', delete=False) as output:
            temporary = Path(output.name)
            output.write(path.read_bytes())
            output.flush()
            os.fsync(output.fileno())
        try:
            os.link(temporary, backup)
        except FileExistsError:
            if not backup.is_file() or backup.is_symlink():
                raise StorageCorruptionError(f'A cópia {backup.name} não é um arquivo de biblioteca válido.')
            validate_library(read(backup, []))
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _records(value, filename):
    if not isinstance(value, list) or any(not isinstance(record, dict) for record in value):
        raise StorageCorruptionError(f'O arquivo {filename} deve conter uma lista de registros. Os dados foram preservados.')
    for record in value:
        if record.get('track_id') is not None and not isinstance(record['track_id'], str):
            raise StorageCorruptionError(f'O arquivo {filename} contém um identificador inválido. Os dados foram preservados.')
    return value


def _receipts(value):
    if not isinstance(value, list) or not all(isinstance(identifier, str) for identifier in value):
        raise StorageCorruptionError('O arquivo history_receipts.json está inválido. Os dados foram preservados.')
    return set(value)


def _record_key(record):
    if record.get('track_id'):
        return 'id', record['track_id']
    # Old records without IDs remain unchanged; this identity is never saved.
    return 'record', json.dumps(record, sort_keys=True, ensure_ascii=False)


class Store:
    def __init__(self, *, legacy_catalog=False):
        self._data = Path(DATA)
        with data_lock(self._data):
            self._load(legacy_catalog)

    def _load(self, legacy_catalog):
        library_path = self._data / 'library.json'
        library, self._library_revision = _snapshot(library_path, None)
        existed = self._library_revision is not None
        packs_path = self._data / 'library_packs.json'
        applied = read(packs_path, [])
        if not isinstance(applied, list) or not all(isinstance(pack, str) for pack in applied):
            raise StorageCorruptionError('Registro de pacotes da biblioteca inválido. Os dados foram preservados.')
        from .catalog import (CATALOG_ID, EXTRA_PACK_ID, RETIREMENT_ID,
                              append_extra_pack, retire_categories, refresh_library)
        if not existed and {CATALOG_ID, PROMPT_PACK_ID, EXTRA_PACK_ID, RETIREMENT_ID}.intersection(applied):
            raise StorageCorruptionError('library.json não foi encontrado para uma biblioteca já instalada. Restaure uma cópia válida; os outros dados foram preservados.')
        self.library = validate_library(library) if existed else load_default_library(legacy_catalog=legacy_catalog)
        if (not legacy_catalog and existed and not packs_path.exists()
                and any(item.get('source') in (CATALOG_ID, EXTRA_PACK_ID) for item in self.library)
                and not (self._data / f'library-migration-{CATALOG_ID}.json').exists()):
            raise StorageCorruptionError('library_packs.json não foi encontrado para uma biblioteca Studio existente. Nenhum prompt foi reposto; restaure o registro correspondente à biblioteca.')
        self.settings = read(self._data / 'settings.json', {'folder': '', 'brave': '', 'quantity': 10})
        if not isinstance(self.settings, dict):
            raise StorageCorruptionError('O arquivo settings.json está inválido. Os dados foram preservados.')
        self._settings_base = copy.deepcopy(self.settings)
        self.history = _records(read(self._data / 'history.json', []), 'history.json')
        self._history_base = copy.deepcopy(self.history)
        self.receipts = _receipts(read(self._data / 'history_receipts.json', []))
        self._receipts_base = self.receipts.copy()
        ledgers = []
        for filename in ('execution.json', 'pending_generation.json'):
            ledger = read(self._data / filename, {})
            if not isinstance(ledger, dict):
                raise StorageCorruptionError(f'O arquivo {filename} está inválido. Os dados foram preservados.')
            ledgers.append(_records(ledger.get('saved', []), filename))
        # Validate all saved inputs before changing the library or a marker.
        pack_id = PROMPT_PACK_ID if legacy_catalog else CATALOG_ID
        if pack_id not in applied:
            if legacy_catalog:
                def transform(items):
                    ids = {item['id'] for item in items}
                    texts = {normalized_prompt(item['styles']) for item in items}
                    return validate_library(items + [item for item in load_prompt_pack()
                        if item['id'] not in ids and normalized_prompt(item['styles']) not in texts])
            else:
                transform = lambda items: refresh_library(items, applied)
            self._migrate_library(pack_id, applied, existed, transform)
            applied = read(packs_path, [])
        if not legacy_catalog and EXTRA_PACK_ID not in applied:
            # Studio v2 is already installed on existing 1.4.0 profiles. Only
            # append the new pack; do not refresh or restore older presets.
            self._migrate_library(EXTRA_PACK_ID, applied, existed, append_extra_pack)
            applied = read(packs_path, [])
        if not legacy_catalog and RETIREMENT_ID not in applied:
            self._migrate_library(RETIREMENT_ID, applied, existed, retire_categories)
        self._library_base = copy.deepcopy(self.library)
        known = {_record_key(record) for record in self.history}
        for records in ledgers:
            for record in records:
                key = _record_key(record)
                if key not in known and record.get('track_id') not in self.receipts:
                    self.history.append(record)
                    known.add(key)
        self._save_history_locked()

    def _migrate_library(self, pack_id, applied, existed, transform):
        library_path = self._data / 'library.json'
        journal_path = self._data / f'library-migration-{pack_id}.json'
        journal = read(journal_path, None)
        if journal is not None:
            def valid_hash(value):
                return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)
            if (not isinstance(journal, dict) or journal.get('version') != 1 or journal.get('catalog') != pack_id
                    or 'before_hash' not in journal or not valid_hash(journal.get('after_hash'))
                    or (journal.get('before_hash') is not None and not valid_hash(journal['before_hash']))):
                raise StorageCorruptionError(f'O arquivo {journal_path.name} está inválido. A biblioteca foi preservada.')
            if self._library_revision == journal['after_hash']:
                # Only our transaction receipt proves a completed library write;
                # a lone item bearing this source could be a partial import.
                write(self._data / 'library_packs.json', applied + [pack_id])
                self._cleanup_journal(journal_path)
                return
            if self._library_revision != journal.get('before_hash'):
                raise StorageConflictError('A biblioteca mudou durante uma atualização pendente. Os arquivos foram preservados; revise a biblioteca e sua cópia antes de continuar.')
        refreshed = self.library if not existed else validate_library(transform(self.library))
        if existed:
            backup_library(library_path, pack_id)
        before_hash = self._library_revision
        after_hash = hashlib.sha256(json.dumps(refreshed, ensure_ascii=False, indent=2).encode('utf-8')).hexdigest()
        write(journal_path, {'version': 1, 'catalog': pack_id, 'before_hash': before_hash, 'after_hash': after_hash})
        if _file_hash(library_path) != before_hash:
            raise StorageConflictError('A biblioteca foi alterada por outra instância durante a atualização. Os dados foram preservados.')
        if before_hash != after_hash:
            write(library_path, refreshed)
        self.library, self._library_revision = refreshed, after_hash
        write(self._data / 'library_packs.json', applied + [pack_id])
        self._cleanup_journal(journal_path)

    @staticmethod
    def _cleanup_journal(path):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            # The applied marker is durable. A leftover receipt is harmless
            # and must not turn a completed migration into an application error.
            pass

    def _history_plan(self):
        _records(self.history, 'history.json')
        _receipts(list(self.receipts))
        history_path, receipts_path = self._data / 'history.json', self._data / 'history_receipts.json'
        if (self.history == self._history_base and self.receipts == self._receipts_base
                and history_path.exists() and receipts_path.exists()):
            return None
        disk = _records(read(history_path, []), 'history.json')
        receipts = _receipts(read(receipts_path, []))
        baseline = {_record_key(record): record for record in self._history_base}
        local = {_record_key(record): record for record in self.history}
        removed = baseline.keys() - local.keys()
        merged = [record for record in disk if _record_key(record) not in removed]
        positions = {_record_key(record): index for index, record in enumerate(merged)}
        for key, record in local.items():
            if key in positions:
                if key in baseline and record != baseline[key]:
                    current = merged[positions[key]]
                    if current != baseline[key] and current != record:
                        raise StorageConflictError('O histórico foi editado em outra instância. Os registros foram preservados.')
                    merged[positions[key]] = record
            elif key not in baseline and record.get('track_id') not in receipts:
                positions[key] = len(merged)
                merged.append(record)
        receipts.update(self.receipts)
        receipts.update(record['track_id'] for record in self.history if record.get('track_id'))
        return merged, receipts

    def _publish_history(self, plan):
        if plan is None:
            return
        history, receipts = plan
        history_path, receipts_path = self._data / 'history.json', self._data / 'history_receipts.json'
        if not history_path.exists() or read(history_path, []) != history:
            write(history_path, history)
        if not receipts_path.exists() or _receipts(read(receipts_path, [])) != receipts:
            write(receipts_path, sorted(receipts))
        self.history, self.receipts = history, receipts
        self._history_base, self._receipts_base = copy.deepcopy(history), receipts.copy()

    def _save_history_locked(self):
        self._publish_history(self._history_plan())

    def save_history(self):
        with data_lock(self._data):
            self._save_history_locked()

    def save(self):
        with data_lock(self._data):
            # Read/validate every plan before publishing any file. An unchanged
            # stale library is skipped; a conflicting edit requires recovery.
            library_changed = self.library != self._library_base
            if library_changed:
                validate_library(self.library)
                current, revision = _snapshot(self._data / 'library.json', None)
                if revision != self._library_revision and current != self.library:
                    raise StorageConflictError('A biblioteca foi editada em outra instância. Sua edição não sobrescreveu os dados mais recentes; reabra a biblioteca antes de salvar.')
            if not isinstance(self.settings, dict):
                raise ValueError('As configurações devem ser um objeto.')
            settings = None
            if self.settings != self._settings_base or not (self._data / 'settings.json').exists():
                settings = read(self._data / 'settings.json', copy.deepcopy(self._settings_base))
                if not isinstance(settings, dict):
                    raise StorageCorruptionError('O arquivo settings.json está inválido. Os dados foram preservados.')
                absent = object()
                for key in self._settings_base.keys() | self.settings.keys():
                    old, local = self._settings_base.get(key, absent), self.settings.get(key, absent)
                    if old == local:
                        continue
                    current = settings.get(key, absent)
                    if current != old and current != local:
                        raise StorageConflictError('As configurações foram editadas em outra instância. Os dados foram preservados.')
                    if local is absent:
                        settings.pop(key, None)
                    else:
                        settings[key] = local
            history_plan = self._history_plan()
            if library_changed:
                write(self._data / 'library.json', self.library)
                self._library_revision = _file_hash(self._data / 'library.json')
                self._library_base = copy.deepcopy(self.library)
            if settings is not None:
                write(self._data / 'settings.json', settings)
                self.settings, self._settings_base = settings, copy.deepcopy(settings)
            self._publish_history(history_plan)
