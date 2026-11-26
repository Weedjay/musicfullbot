"""Deterministic source archive with explicit inputs; never includes user data."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[2]
ARCHIVE_NAME = 'MusicFullBot_3.1_Fontes_Instalador.zip'
MANIFEST_NAME = 'SOURCE-MANIFEST.json'
TOP_FILES = (
    'main.py', 'presets.json', 'prompt_pack_2800.json', 'prompt_catalog_v2.json',
    'prompt_pack_gym_comedy.json', 'musicful_selectors.json', 'requirements.txt',
    'requirements-lock.txt', 'MusicFullBot.spec', 'MusicFullBotFast.spec',
    'INSTALAR_DEPENDENCIAS.bat', 'ABRIR_MUSICFULL.bat', 'GERAR_EXE.bat',
    'GERAR_VERSAO_RAPIDA.bat', 'LEIA-ME.md', 'VALIDACAO.md', 'MUSICFUL_FLUXO.md',
    'VERSAO_PROFISSIONAL.md', '.gitignore',
)
SOURCE_DIRECTORIES = ('musicfull', 'installer', 'tools', 'tests')
ASSET_FILES = ('assets/musicfull.ico', 'assets/musicfull.png', 'assets/studio-art-manifest.json')
ASSET_DIRECTORIES = ('assets/premium',)
REQUIRED = (
    'main.py', 'MusicFullBot.spec', 'MusicFullBotFast.spec', 'requirements-lock.txt',
    'musicfull/web_assets/index.html', 'musicfull/webview_runtime.py',
    'installer/setup.py', 'installer/ui.py', 'installer/art.py', 'installer/VALIDACAO.txt',
    'installer/engine/musicfull.iss', 'installer/engine/controller.py',
    'installer/engine/protocol.py', 'installer/engine/snapshot.py',
    'installer/engine/install-marker.ini',
    'installer/build/MusicFullBotSetup.spec', 'installer/build/build_setup.py',
    'installer/build/setup-version-info.txt', 'installer/build/app-version-info.txt',
    'installer/build/README.md', 'installer/build/package_sources.py',
    'installer/assets/brand_wave.png', 'installer/assets/musicfull.ico',
    'assets/musicfull.ico', 'assets/musicfull.png', 'assets/premium/brand_wave.png',
    'presets.json', 'prompt_pack_2800.json', 'prompt_catalog_v2.json',
    'prompt_pack_gym_comedy.json', 'musicful_selectors.json',
)
SOURCE_EXTENSIONS = {'.py', '.json', '.spec', '.bat', '.md', '.txt', '.iss', '.isl', '.ini',
                     '.ico', '.png', '.jpg', '.jpeg', '.svg', '.ttf', '.otf', '.woff', '.woff2',
                     '.html', '.css', '.js', '.mjs', '.map', '.webmanifest'}
SOURCE_INI_FILES = {'installer/engine/install-marker.ini'}
SOURCE_NOTICE_NAMES = {'license', 'licence', 'copying', 'notice', 'ofl'}
EXCLUDED_PARTS = {
    '.git', '.codex', '.aws', '.tools', '.test-data', '__pycache__',
    'build-output', 'dist', 'browser-profile', 'browser-profiles', 'ui-profile', 'webview-profile', 'stopped_batches', 'recovery',
    'node_modules', 'site-packages', 'installer-logs',
}
PRIVATE_NAMES = {
    'settings.json', 'library.json', 'history.json', 'history_receipts.json',
    'execution.json', 'pending_generation.json', 'library_packs.json',
    'cookies', 'login data', 'web data', 'local state', 'credentials.json',
    'secrets.json', '.storage.lock',
}


class SourcePackageError(RuntimeError):
    pass


def excluded(relative: Path) -> bool:
    parts = tuple(part.casefold() for part in relative.parts)
    if any(part in EXCLUDED_PARTS or part.startswith(('.venv', 'venv-', '.env'))
           for part in parts):
        return True
    name = relative.name.casefold()
    return (name in PRIVATE_NAMES or name.startswith(('original_', 'diagnostics.jsonl', 'musicfull.log'))
            or name == 'origem.md' or relative.suffix.casefold() in {'.key', '.pem', '.pfx', '.p12'})


def _check_regular(path: Path, root: Path) -> None:
    """Reject links/junctions rather than following content outside the selection."""
    try:
        metadata = path.lstat()
        reparse = bool(getattr(metadata, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        if path.is_symlink() or reparse or not path.resolve().is_relative_to(root):
            raise SourcePackageError('Link ou caminho externo não permitido: ' + str(path.relative_to(root)))
    except OSError as error:
        raise SourcePackageError('Não foi possível conferir um arquivo de fonte: ' + str(path)) from error


def source_files(root: Path) -> list[Path]:
    root = root.resolve()
    selected = {}

    def add(path):
        relative = path.relative_to(root)
        if excluded(relative):
            return
        _check_regular(path, root)
        if path.is_file():
            selected[relative.as_posix()] = path

    for name in TOP_FILES + ASSET_FILES:
        path = root / name
        if path.exists() or path.is_symlink():
            add(path)
    for name in SOURCE_DIRECTORIES + ASSET_DIRECTORIES:
        directory = root / name
        if not directory.exists():
            continue
        _check_regular(directory, root)
        for parent, directories, files in os.walk(directory, followlinks=False):
            current = Path(parent)
            kept = []
            for child in sorted(directories):
                path = current / child
                if not excluded(path.relative_to(root)):
                    _check_regular(path, root)
                    kept.append(child)
            directories[:] = kept
            for child in sorted(files):
                path = current / child
                if path.suffix.casefold() in SOURCE_EXTENSIONS or path.name.casefold() in SOURCE_NOTICE_NAMES:
                    if (path.suffix.casefold() == '.ini'
                            and path.relative_to(root).as_posix() not in SOURCE_INI_FILES):
                        continue
                    add(path)
    missing = [name for name in REQUIRED if name not in selected]
    if missing:
        raise SourcePackageError('Fontes obrigatórias ausentes: ' + ', '.join(missing))
    return [selected[name] for name in sorted(selected)]


def _entry(name: str) -> zipfile.ZipInfo:
    entry = zipfile.ZipInfo(name, date_time=(2026, 11, 15, 0, 0, 0))
    entry.compress_type = zipfile.ZIP_DEFLATED
    entry.create_system = 3
    entry.external_attr = 0o100644 << 16
    return entry


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def validate_report_path(root: Path, output: Path, destination: Path) -> Path:
    root, output, destination = root.resolve(), output.resolve(), destination.resolve()
    # Build reports belong in an excluded output directory; the ZIP's input
    # exclusion predicate must therefore not be reused to reject report paths.
    if (destination.suffix.casefold() != '.json' or destination == output
            or destination in source_files(root) or destination.name.casefold() in PRIVATE_NAMES):
        raise SourcePackageError('Escolha um relatório JSON separado das fontes, dados e ZIP.')
    relative = destination.relative_to(root) if destination.is_relative_to(root) else destination
    parts = {part.casefold() for part in relative.parts}
    if parts & {'browser-profile', 'browser-profiles', 'ui-profile', 'webview-profile', 'stopped_batches', '.git', '.codex', '.aws'}:
        raise SourcePackageError('O relatório não pode ser gravado em perfil ou diretório protegido.')
    return destination


def build_source_zip(root: Path, output: Path) -> dict:
    root = root.resolve()
    output = output.resolve()
    files = source_files(root)
    if output.suffix.casefold() != '.zip' or output in files:
        raise SourcePackageError('O destino deve ser um arquivo ZIP separado das fontes.')
    output.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=output.name + '.', suffix='.tmp', dir=output.parent)
    os.close(handle)
    temporary = Path(temporary_name)
    try:
        inventory = []
        with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in files:
                _check_regular(path, root)
                data = path.read_bytes()
                name = path.relative_to(root).as_posix()
                digest = hashlib.sha256(data).hexdigest()
                inventory.append({'path': name, 'bytes': len(data), 'sha256': digest})
                archive.writestr(_entry(name), data)
            manifest = {
                'schema': 1, 'product': 'MusicFull Bot', 'version': '3.1.0',
                'kind': 'source-only', 'files': inventory,
                'privacy': {'user_data_included': False, 'browser_profile_included': False,
                            'environments_included': False, 'compiled_releases_included': False},
            }
            manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
            archive.writestr(_entry(MANIFEST_NAME), manifest_bytes)
        # A source edit during packaging invalidates the result before publication.
        after = source_files(root)
        if files != after:
            raise SourcePackageError('A seleção de fontes mudou durante o empacotamento. Congele e tente novamente.')
        for path, record in zip(files, inventory):
            _check_regular(path, root)
            if _sha256(path) != record['sha256']:
                raise SourcePackageError('Uma fonte mudou durante o empacotamento: ' + record['path'])
        archive_sha256 = _sha256(temporary)
        os.replace(temporary, output)
        return {
            'success': True, 'version': '3.1.0', 'archive': output.name,
            'archive_sha256': archive_sha256, 'archive_bytes': output.stat().st_size,
            'source_files': len(inventory), 'source_bytes': sum(item['bytes'] for item in inventory),
            'manifest_sha256': hashlib.sha256(manifest_bytes).hexdigest(),
            'privacy': manifest['privacy'], 'sources_verified_after_read': True,
        }
    finally:
        temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Empacotar somente fontes revisadas do instalador 3.1.')
    parser.add_argument('--output', type=Path, default=ROOT / 'dist' / ARCHIVE_NAME)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args(argv)
    destination = None
    if args.report:
        destination = validate_report_path(ROOT, args.output, args.report)
    report = build_source_zip(ROOT, args.output)
    if destination:
        destination.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary_name = tempfile.mkstemp(prefix=destination.name + '.', suffix='.tmp', dir=destination.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(handle, 'w', encoding='utf-8') as stream:
                stream.write(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
