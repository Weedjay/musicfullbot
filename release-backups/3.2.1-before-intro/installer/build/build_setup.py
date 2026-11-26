"""Build App onedir -> native Inno engine -> onefile visual setup.

No installation, uninstallation, browser launch or personal profile access is
performed here. All build intermediates stay under installer/build-output.
"""
import argparse
import ast
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'installer/build-output'
APP_DIR = OUTPUT / 'app/MusicFullBot-Rapido'
ENGINE = OUTPUT / 'setup-engine.exe'
ENGINE_SCRIPT = ROOT / 'installer/engine/musicfull.iss'
ENGINE_SOURCE_ASSETS = ('installer/engine/install-marker.ini', 'assets/musicfull.ico')
ENGINE_COMPILER_ASSETS = ('Languages/BrazilianPortuguese.isl',)
SETUP_SPEC = ROOT / 'installer/build/MusicFullBotSetup.spec'
FINAL_SETUP = ROOT / 'dist/MusicFullBot_Setup_3.2.1.exe'
PRODUCT_VERSION = '3.2.1'
RESOURCE_FILES = ('presets.json', 'prompt_pack_2800.json', 'prompt_catalog_v2.json',
                  'prompt_pack_gym_comedy.json', 'musicful_selectors.json')
WEB_ASSETS_RELATIVE = Path('musicfull/web_assets')
WEBVIEW_REQUIRED = (
    'webview/lib/Microsoft.Web.WebView2.Core.dll',
    'webview/lib/Microsoft.Web.WebView2.WinForms.dll',
    'webview/lib/runtimes/win-x64/native/WebView2Loader.dll',
    'pythonnet/runtime/Python.Runtime.dll',
    'clr_loader/ffi/dlls/amd64/ClrLoader.dll',
)
PRIVATE_NAMES = {
    'settings.json', 'library.json', 'history.json', 'history_receipts.json',
    'execution.json', 'pending_generation.json', 'library_packs.json',
    'musicfull.log', 'diagnostics.jsonl', '.storage.lock',
    'cookies', 'login data', 'web data', 'local state',
}
PRIVATE_PARTS = {'browser-profile', 'browser-profiles', 'ui-profile', 'webview-profile', 'stopped_batches', '.test-data', '.git', '.codex',
                 '.aws', 'recovery', '__pycache__', '.venv', '.venv-local'}


class BuildError(RuntimeError):
    pass


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def publish(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent,
                                         prefix=path.name + '-', suffix='.tmp', delete=False) as output:
            temporary = Path(output.name)
            json.dump(value, output, ensure_ascii=False, indent=2)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def find_iscc(explicit=None):
    candidates = [Path(explicit)] if explicit else [ROOT / '.tools/InnoSetup/ISCC.exe']
    if not explicit:
        located = shutil.which('ISCC.exe')
        if located:
            candidates.append(Path(located))
    for path in candidates:
        if path.is_file():
            return path.resolve()
    raise BuildError('ISCC.exe não encontrado. Use --iscc CAMINHO ou .tools/InnoSetup/ISCC.exe.')


def app_version(path=None):
    path = path or ROOT / 'musicfull/version.py'
    for item in ast.parse(path.read_text(encoding='utf-8')).body:
        if isinstance(item, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'APP_VERSION' for t in item.targets):
            return ast.literal_eval(item.value)
    raise BuildError('APP_VERSION não foi encontrado no aplicativo.')


def app_sources():
    files = list((ROOT / 'musicfull').rglob('*.py'))
    files += [ROOT / name for name in ('main.py', 'MusicFullBot.spec', 'MusicFullBotFast.spec',
                                       'installer/build/app-version-info.txt', *RESOURCE_FILES)]
    files += list((ROOT / 'assets/premium').glob('*'))
    files += [path for path in (ROOT / WEB_ASSETS_RELATIVE).rglob('*') if path.is_file()]
    files += [ROOT / 'assets/musicfull.ico', ROOT / 'assets/musicfull.png', ROOT / 'requirements-lock.txt']
    return {path.relative_to(ROOT).as_posix(): sha256(path) for path in sorted(set(files)) if path.is_file()}


def private_entry(relative):
    parts = [part.casefold() for part in Path(relative).parts]
    return (any(part in PRIVATE_PARTS or part.startswith('.venv-') for part in parts)
            or bool(parts and (parts[-1] in PRIVATE_NAMES or parts[-1].startswith('diagnostics.jsonl.')))
            or Path(relative).suffix.casefold() in {'.mp3', '.wav', '.flac', '.m4a', '.ogg'})


def payload_files(directory):
    directory = Path(directory).resolve()
    if not directory.is_dir():
        raise BuildError(f'Pasta onedir ausente: {directory}')
    for base, folders, filenames in os.walk(directory, followlinks=False):
        for name in folders + filenames:
            path = Path(base) / name
            if (path.is_symlink() or getattr(path, 'is_junction', lambda: False)()
                    or not path.resolve().is_relative_to(directory)):
                raise BuildError(f'Link/reparse point não permitido no payload: {path.relative_to(directory)}')
        for name in filenames:
            path = Path(base) / name
            relative = path.relative_to(directory)
            if private_entry(relative):
                raise BuildError(f'Dado pessoal/ambiente de desenvolvimento no payload: {relative}')
            yield path, relative.as_posix()


def audit_payload(directory):
    directory = Path(directory).resolve()
    internal = directory / '_internal'
    required = ['MusicFullBot.exe'] + ['_internal/' + name for name in RESOURCE_FILES]
    required += ['_internal/assets/musicfull.ico', '_internal/assets/musicfull.png',
                 '_internal/assets/premium/brand_wave.png', '_internal/playwright/driver/node.exe',
                 '_internal/playwright/driver/package/cli.js', '_internal/_tcl_data/init.tcl', '_internal/_tk_data/tk.tcl']
    required += ['_internal/' + name for name in WEBVIEW_REQUIRED]
    required += ['_internal/' + (WEB_ASSETS_RELATIVE / 'index.html').as_posix()]
    missing = [name for name in required if not (directory / name).is_file()]
    python_dlls = [path.name for path in internal.glob('python3*.dll')]
    ffmpeg = list((internal / 'imageio_ffmpeg/binaries').glob('ffmpeg*.exe'))
    if not python_dlls:
        missing.append('_internal/python3*.dll')
    if not ffmpeg:
        missing.append('_internal/imageio_ffmpeg/binaries/ffmpeg*.exe')
    webview_js = list((internal / 'webview/js').rglob('*.js'))
    if not webview_js:
        missing.append('_internal/webview/js/*.js')
    if missing:
        raise BuildError('Recursos ausentes no aplicativo onedir: ' + ', '.join(missing))
    for name in RESOURCE_FILES:
        if sha256(internal / name) != sha256(ROOT / name):
            raise BuildError('Banco/configuração empacotado difere da fonte atual: ' + name)
    web_files = [path for path in (ROOT / WEB_ASSETS_RELATIVE).rglob('*') if path.is_file()]
    if not web_files:
        raise BuildError('Interface web ausente nas fontes: musicfull/web_assets.')
    for source in web_files:
        relative = source.relative_to(ROOT)
        packed = internal / relative
        if not packed.is_file() or sha256(packed) != sha256(source):
            raise BuildError('Interface web empacotada difere da fonte atual: ' + relative.as_posix())
    # Metadata only: imports no GUI and never constructs Store in a real profile.
    sys.path.insert(0, str(ROOT))
    from musicfull.visual_assets import ASSET_NAMES
    for name in ASSET_NAMES:
        if not (internal / 'assets/premium' / name).is_file():
            raise BuildError('Arte ausente no aplicativo onedir: ' + name)
        if sha256(internal / 'assets/premium' / name) != sha256(ROOT / 'assets/premium' / name):
            raise BuildError('Arte empacotada difere da fonte atual: ' + name)
    inventory = [{'path': relative, 'bytes': path.stat().st_size, 'sha256': sha256(path)}
                 for path, relative in payload_files(directory)]
    inventory.sort(key=lambda item: item['path'])
    return {'layout': 'PyInstaller onedir', 'resource_root': '_internal',
            'total_files': len(inventory), 'total_bytes': sum(item['bytes'] for item in inventory),
            'payload_fingerprint': fingerprint(inventory), 'required_resources': required,
            'python_dlls': sorted(python_dlls), 'ffmpeg_files': [p.name for p in ffmpeg],
            'web_assets_files_verified': len(web_files), 'webview_bridge_js_files': len(webview_js),
            'category_art_files_verified': len(ASSET_NAMES), 'files': inventory,
            'privacy': {'personal_data_entries': 0, 'browser_profiles': 0, 'music_files': 0,
                        'managed_browser_required': False, 'browser_strategy': 'embedded WebView2; optional Brave/Chrome',
                        'writable_data': '%LOCALAPPDATA%/MusicFull Bot'}}


def copy_inno_notice(compiler, payload):
    source = compiler.parent / 'license.txt'
    if not source.is_file():
        raise BuildError('A licença license.txt do mesmo compilador Inno deve acompanhar a ferramenta de build.')
    for directory in (OUTPUT / 'notices', Path(payload) / 'LICENSES'):
        directory.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, directory / 'InnoSetup-LICENSE.txt')


def command_app():
    return [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
            '--distpath', str(OUTPUT / 'app'), '--workpath', str(OUTPUT / 'pyinstaller-app'),
            str(ROOT / 'MusicFullBotFast.spec')]


def command_engine(compiler):
    return [str(compiler), '/Qp', '/DPayloadDir=' + str(APP_DIR),
            '/DEngineOutputDir=' + str(OUTPUT), '/DEngineBaseName=setup-engine',
            '/DProductVersion=' + PRODUCT_VERSION, str(ENGINE_SCRIPT)]


def command_setup():
    return [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
            '--distpath', str(ROOT / 'dist'), '--workpath', str(OUTPUT / 'pyinstaller-setup'), str(SETUP_SPEC)]


def run_step(name, command):
    log = OUTPUT / 'logs' / f'{name}.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    environment = dict(os.environ, PYTHONIOENCODING='utf-8', PYINSTALLER_CONFIG_DIR=str(OUTPUT / 'pyinstaller-cache'))
    started = time.perf_counter()
    print(f'[{name}] Build em andamento; log: {log}', flush=True)
    with log.open('w', encoding='utf-8') as output:
        result = subprocess.run(command, cwd=ROOT, env=environment, stdout=output, stderr=subprocess.STDOUT,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise BuildError(f'{name} falhou (código {result.returncode}). Consulte {log}.')
    return {'command': command, 'exit_code': result.returncode,
            'seconds': round(time.perf_counter() - started, 3), 'log': str(log.relative_to(ROOT))}


def read_manifest(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise BuildError(f'Manifesto de build ausente/inválido: {path.name}') from error


def current_engine_inputs(compiler, payload_fingerprint):
    """Hash every selected non-payload file consumed by the native compiler."""
    sources = {'installer/engine/musicfull.iss': ENGINE_SCRIPT}
    sources.update({name: ROOT / name for name in ENGINE_SOURCE_ASSETS})
    compiler_assets = {name: Path(compiler).parent / name for name in ENGINE_COMPILER_ASSETS}
    for name, path in {**sources, **compiler_assets}.items():
        if not path.is_file():
            raise BuildError('Recurso consumido pelo engine ausente: ' + name)
    marker = (ROOT / 'installer/engine/install-marker.ini').read_bytes()
    try:
        if not marker.startswith(b'\xff\xfe') or '[MusicFullBot]' not in marker.decode('utf-16'):
            raise ValueError('Expected UTF-16LE BOM and the product section.')
    except (UnicodeError, ValueError) as error:
        raise BuildError('install-marker.ini precisa preservar UTF-16LE com BOM e a seção MusicFullBot.') from error
    return {'payload_fingerprint': payload_fingerprint, 'script_sha256': sha256(ENGINE_SCRIPT),
            'source_hashes': {name: sha256(path) for name, path in sorted(sources.items())},
            'compiler_asset_hashes': {name: sha256(path) for name, path in sorted(compiler_assets.items())},
            'compiler_sha256': sha256(compiler), 'version': PRODUCT_VERSION}


def assert_engine_reusable(inputs, manifest_path=None, engine_path=None):
    manifest_path = manifest_path or OUTPUT / 'engine-manifest.json'
    engine_path = engine_path or ENGINE
    previous = read_manifest(manifest_path)
    if (previous.get('inputs') != inputs or not engine_path.is_file()
            or previous.get('sha256') != sha256(engine_path)):
        raise BuildError('--skip-engine recusado: engine não corresponde ao payload/script/assets/compilador atuais.')


def build(args):
    if sys.platform != 'win32' or struct.calcsize('P') != 8:
        raise BuildError('Gere este instalador em Windows 64 bits com Python 64 bits.')
    for package in ('pyinstaller', 'customtkinter', 'Pillow', 'pywebview', 'pythonnet', 'clr_loader'):
        importlib.metadata.version(package)
    if app_version() != PRODUCT_VERSION:
        raise BuildError(f'Atualize APP_VERSION para {PRODUCT_VERSION} antes deste build.')
    compiler = find_iscc(args.iscc)
    if not args.app_only and not ENGINE_SCRIPT.is_file():
        raise BuildError('installer/engine/musicfull.iss não foi encontrado.')
    if not args.app_only and not args.skip_setup and not (ROOT / 'installer/setup.py').is_file():
        raise BuildError('installer/setup.py não foi encontrado; use --skip-setup apenas para preparar o engine.')
    report = {'success': False, 'version': PRODUCT_VERSION, 'stages': {},
              'build_mode': 'app-only' if args.app_only else 'prepare-engine' if args.skip_setup else 'complete',
              'final_setup_built': False,
              'compiler': {'path': str(compiler), 'sha256': sha256(compiler)},
              'python': sys.version, 'python_bits': 64, 'installation_executed': False,
              'signing': 'No application Authenticode certificate is configured.'}
    report_path = args.report or OUTPUT / 'build-report.json'
    publish(report_path, report)
    try:
        sources = app_sources()
        source_fingerprint = fingerprint(sources)
        license_path = compiler.parent / 'license.txt'
        if not license_path.is_file():
            raise BuildError('license.txt deve acompanhar o compilador Inno Setup.')
        license_hash = sha256(license_path)
        manifest_path = OUTPUT / 'app-inventory.json'
        if args.skip_app:
            previous = read_manifest(manifest_path)
            if previous.get('source_fingerprint') != source_fingerprint:
                raise BuildError('--skip-app recusado: fontes do app mudaram desde o payload verificado.')
            if previous.get('inno_license_sha256') != license_hash:
                raise BuildError('--skip-app recusado: licença do compilador foi alterada.')
            payload = audit_payload(APP_DIR)
            if previous.get('payload_fingerprint') != payload['payload_fingerprint']:
                raise BuildError('--skip-app recusado: conteúdo do payload mudou.')
            notices = OUTPUT / 'notices'
            notices.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(license_path, notices / 'InnoSetup-LICENSE.txt')
        else:
            report['stages']['app'] = run_step('app', command_app())
            copy_inno_notice(compiler, APP_DIR)
            payload = audit_payload(APP_DIR)
            payload.update(source_fingerprint=source_fingerprint, source_hashes=sources, inno_license_sha256=license_hash)
            publish(manifest_path, payload)
        report['payload'] = {key: value for key, value in payload.items() if key not in ('files', 'source_hashes')}
        if args.app_only:
            report['success'] = True
            return report
        engine_inputs = current_engine_inputs(compiler, payload['payload_fingerprint'])
        engine_manifest_path = OUTPUT / 'engine-manifest.json'
        if args.skip_engine:
            assert_engine_reusable(engine_inputs, engine_manifest_path)
        else:
            report['stages']['engine'] = run_step('engine', command_engine(compiler))
            if not ENGINE.is_file():
                raise BuildError('O compilador não produziu setup-engine.exe.')
            if current_engine_inputs(compiler, payload['payload_fingerprint']) != engine_inputs:
                raise BuildError('Fontes/assets do engine mudaram durante o build. Congele e gere novamente.')
            publish(engine_manifest_path, {'inputs': engine_inputs, 'sha256': sha256(ENGINE), 'bytes': ENGINE.stat().st_size})
        report['engine'] = {'sha256': sha256(ENGINE), 'bytes': ENGINE.stat().st_size}
        if not args.skip_setup:
            report['stages']['setup'] = run_step('setup', command_setup())
            if not FINAL_SETUP.is_file():
                raise BuildError('O wrapper visual não foi produzido.')
            report['setup'] = {'path': str(FINAL_SETUP.relative_to(ROOT)), 'sha256': sha256(FINAL_SETUP),
                               'bytes': FINAL_SETUP.stat().st_size}
            report['final_setup_built'] = True
        report['success'] = True
    except Exception as error:
        report.update(error=f'{type(error).__name__}: {error}', traceback=traceback.format_exc())
        raise
    finally:
        publish(report_path, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--iscc', type=Path, help='Path to the verified local Inno Setup compiler.')
    parser.add_argument('--skip-app', action='store_true', help='Reuse only a source/hash-matching audited app payload.')
    parser.add_argument('--app-only', action='store_true', help='Build/audit app and its manifest without compiling or inspecting the engine.')
    parser.add_argument('--skip-engine', action='store_true', help='Reuse only an engine matching the current audited payload and script.')
    parser.add_argument('--skip-setup', action='store_true', help='Prepare app+engine without building the visual wrapper yet.')
    parser.add_argument('--audit-only', type=Path, metavar='ONEDIR', help='Read-only resource/privacy inventory; no build or install.')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    try:
        if args.audit_only:
            report = audit_payload(args.audit_only)
            if args.report:
                publish(args.report, report)
        else:
            report = build(args)
        print(json.dumps({key: value for key, value in report.items() if key != 'files'}, ensure_ascii=False, indent=2))
        return 0
    except Exception as error:
        print(f'{type(error).__name__}: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
