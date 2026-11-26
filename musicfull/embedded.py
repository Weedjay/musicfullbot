"""Trial-only Musicful WebView2 child; no pywebview JS bridge or host objects.

All controls/events belong to the host STA. Public operations return concurrent
Futures, so a Playwright worker can await them without blocking the UI thread.
Import/construction does not load .NET, create a profile, or start a browser.
"""
from concurrent.futures import Future, InvalidStateError
import http.client
import json
from pathlib import Path
import socket
import threading
import time
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4
import webbrowser

MUSICFUL_URL = 'https://www.musicful.ai/ai-music-generator/'
OFFICIAL_HOSTS = frozenset(('musicful.ai', 'www.musicful.ai', 'account.musicful.ai'))


def _settle(future, *, value=None, error=None):
    try:
        future.set_result(value) if error is None else future.set_exception(error)
    except InvalidStateError:
        pass  # An asyncio timeout/cancellation may race a native completion.


def allowed_navigation(url, qa_origin=None):
    try:
        parsed = urlsplit(str(url))
        if parsed.username is not None or parsed.password is not None:
            return False
        if parsed.scheme == 'https' and parsed.hostname in OFFICIAL_HOSTS and parsed.port in (None, 443):
            return True
        return bool(qa_origin and parsed.scheme == 'http' and
                    urlunsplit((parsed.scheme, parsed.netloc, '', '', '')) == qa_origin)
    except ValueError:
        return False


def safe_location(url):
    """No auth query, fragment, or userinfo is published in the UI snapshot."""
    try:
        parsed = urlsplit(str(url))
        if parsed.scheme != 'https' or parsed.hostname not in OFFICIAL_HOSTS:
            return ''
        return urlunsplit((parsed.scheme, parsed.hostname, parsed.path, '', ''))
    except ValueError:
        return ''


def allowed_download(url, qa_origin=None):
    try:
        parsed = urlsplit(str(url))
        if parsed.scheme == 'blob':
            return allowed_navigation(str(url)[5:], qa_origin)
        if parsed.scheme == 'https':
            return bool(parsed.hostname and parsed.username is None and parsed.password is None)
        return allowed_navigation(url, qa_origin)
    except ValueError:
        return False


def _qa_origin(value):
    if value is None:
        return None
    parsed = urlsplit(str(value))
    if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or
            parsed.username is not None or parsed.password is not None or not parsed.port or
            parsed.path not in ('', '/') or parsed.query or parsed.fragment):
        raise ValueError('A origem QA deve ser um servidor HTTP explícito em 127.0.0.1.')
    return 'http://127.0.0.1:'+str(parsed.port)


def _unused_port():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        return listener.getsockname()[1]


def _net():
    # pywebview already loads these assemblies for its primary WebView2. Resolve
    # the same packaged files instead of requiring a machine-wide SDK install.
    import clr
    from webview.util import interop_dll_path
    clr.AddReference('System.Windows.Forms')
    clr.AddReference('System.Drawing')
    clr.AddReference(interop_dll_path('Microsoft.Web.WebView2.Core.dll'))
    clr.AddReference(interop_dll_path('Microsoft.Web.WebView2.WinForms.dll'))
    from Microsoft.Web.WebView2.WinForms import CoreWebView2CreationProperties, WebView2
    from System import Action, String
    from System.Drawing import Point, Size
    from System.Threading.Tasks import Task
    return SimpleNamespace(Action=Action, String=String, Task=Task, Point=Point,
                           Size=Size, View=WebView2, Properties=CoreWebView2CreationProperties)


class EmbeddedMusicful:
    def __init__(self, window, data_dir, *, qa_origin=None):
        self.window = window
        self.profile = Path(data_dir).resolve()/'browser-profiles'/'musicful-integrado'
        self.qa_origin = _qa_origin(qa_origin)
        self._lock = threading.RLock()
        self._prepare = None
        self._view = self._core = self._types = None
        self._handlers = []
        self._capture = None
        self._bounds = None
        self._endpoint = None
        self._port = None
        self._target_id = None
        self._bootstrap_url = 'about:blank#musicfull-'+uuid4().hex
        self._state = dict(ready=False, visible=False, disposed=False, url='', error='', downloading=False)

    def status(self):
        with self._lock:
            return self._state.copy()

    def _state_change(self, **values):
        with self._lock:
            if self._state['disposed'] or values.get('disposed'):
                values.update(ready=False, visible=False)
            self._state.update(values)

    def _marshal(self, callback):
        form = getattr(self.window, 'native', None)
        if form is None or form.IsDisposed:
            raise RuntimeError('A janela desktop não está disponível.')
        if self._types is None:
            self._types = _net()
        if form.InvokeRequired:
            form.BeginInvoke(self._types.Action(callback))
        else:
            callback()

    def _submit(self, callback):
        future = Future()
        def execute():
            if future.cancelled():
                return
            try:
                value = callback()
            except Exception as error:
                _settle(future, error=error)
            else:
                _settle(future, value=value)
        try:
            self._marshal(execute)
        except Exception as error:
            _settle(future, error=error)
        return future

    def _subscribe(self, source, name, callback):
        event = getattr(source, name)
        event += callback
        self._handlers.append((source, name, callback))

    def prepare(self):
        with self._lock:
            if self._prepare is not None:
                return self._prepare
            self._prepare = Future()
        scheduled = self._submit(self._create)
        def created(completed):
            try:
                completed.result()
            except Exception as error:
                self._prepare_error(error)
        scheduled.add_done_callback(created)
        return self._prepare

    def _prepare_error(self, error):
        self._state_change(ready=False, error='Não foi possível preparar o navegador integrado.')
        if self._prepare is not None and not self._prepare.done():
            _settle(self._prepare, error=error)

    def _create(self):
        if self._state['disposed']:
            raise RuntimeError('O navegador integrado já foi encerrado.')
        self.profile.mkdir(parents=True, exist_ok=True)
        self._port = _unused_port()
        self._endpoint = 'http://127.0.0.1:'+str(self._port)
        self._view = self._types.View()
        properties = self._types.Properties()
        properties.UserDataFolder = str(self.profile)
        properties.IsInPrivateModeEnabled = False
        properties.AdditionalBrowserArguments = (
            '--remote-debugging-port='+str(self._port)+' --remote-debugging-address=127.0.0.1'
            ' --no-first-run --no-default-browser-check'
            ' --disable-background-timer-throttling --disable-renderer-backgrounding'
            ' --disable-backgrounding-occluded-windows')
        self._view.CreationProperties = properties
        # It must render even if the user leaves Musicful before its first
        # show() request arrives. Keep it live, covered by the app from birth.
        self._view.Visible = True
        self._view.AllowDrop = False
        self.window.native.Controls.Add(self._view)
        self._view.SendToBack()
        self.window.native.webview.BringToFront()
        x, y, width, height = self._default_rectangle()
        self._view.Location = self._types.Point(x, y)
        self._view.Size = self._types.Size(width, height)
        self._view.CreateControl()
        self._subscribe(self._view, 'CoreWebView2InitializationCompleted', self._initialized)
        self._subscribe(self._view, 'Disposed', self._disposed_event)
        self._view.EnsureCoreWebView2Async(None)

    def _initialized(self, sender, args):
        try:
            if not args.IsSuccess:
                raise RuntimeError(str(args.InitializationException))
            if self._state['disposed']:
                return
            self._core = self._view.CoreWebView2
            settings = self._core.Settings
            settings.AreHostObjectsAllowed = False
            settings.IsWebMessageEnabled = False
            settings.AreDevToolsEnabled = False
            settings.AreDefaultContextMenusEnabled = False
            settings.AreBrowserAcceleratorKeysEnabled = False
            settings.IsPasswordAutosaveEnabled = False
            settings.IsGeneralAutofillEnabled = False
            self._subscribe(self._core, 'NavigationStarting', self._navigation)
            self._subscribe(self._core, 'NewWindowRequested', self._popup)
            self._subscribe(self._core, 'SourceChanged', self._source_changed)
            self._subscribe(self._core, 'DownloadStarting', self._download_starting)
            self._core.Navigate(self._bootstrap_url)
            task = self._core.CallDevToolsProtocolMethodAsync('Target.getTargetInfo', '{}')
            task.ContinueWith(self._types.Action[self._types.Task[self._types.String]](self._target_info))
        except Exception as error:
            self._prepare_error(error)

    def _target_info(self, task):
        try:
            info = json.loads(str(task.Result))['targetInfo']
            identifier = info['targetId']
            if not isinstance(identifier, str) or not identifier:
                raise RuntimeError('O controle não informou uma identidade de destino.')
            # Initialization does not guarantee that the HTTP debug endpoint is
            # listening yet. Probe away from the STA and verify its exact ID.
            deadline = time.monotonic()+12
            while time.monotonic() < deadline:
                if self._state['disposed']:
                    raise RuntimeError('O navegador foi encerrado durante a preparação.')
                try:
                    connection = http.client.HTTPConnection('127.0.0.1', self._port, timeout=.5)
                    try:
                        connection.request('GET', '/json/list')
                        response = connection.getresponse()
                        targets = json.loads(response.read(1024*1024)) if response.status == 200 else []
                    finally:
                        connection.close()
                    if any(target.get('id') == identifier for target in targets):
                        self._target_id = identifier
                        self._state_change(ready=True, error='')
                        if not self._prepare.done():
                            _settle(self._prepare, value={'endpoint': self._endpoint, 'target_id': identifier,
                                                         'profile_path': str(self.profile)})
                        return
                except (OSError, ValueError, TypeError):
                    pass
                time.sleep(.1)
            raise TimeoutError('O endpoint local do navegador não ficou disponível.')
        except Exception as error:
            self._prepare_error(error)

    def _navigation(self, sender, args):
        url = str(args.Uri)
        if url == self._bootstrap_url or allowed_navigation(url, self.qa_origin):
            return
        args.Cancel = True
        if bool(args.IsUserInitiated) and not bool(getattr(args, 'IsRedirected', False)):
            self._open_external(url)

    def _popup(self, sender, args):
        args.Handled = True
        url = str(args.Uri)
        if allowed_navigation(url, self.qa_origin):
            self._core.Navigate(url)
        elif bool(args.IsUserInitiated):
            self._open_external(url)

    @staticmethod
    def _open_external(url):
        try:
            parsed = urlsplit(url)
            if parsed.scheme == 'https' and parsed.hostname and parsed.username is None and parsed.password is None:
                webbrowser.open(url)
        except ValueError:
            pass

    def _source_changed(self, sender, args):
        self._state_change(url=safe_location(self._core.Source))

    def _default_rectangle(self):
        form = self.window.native
        # pywebview uses GetDpiForWindow for _scale; WinForms DeviceDpi may
        # remain 96 on a 125% monitor. The primary HTML bar also follows zoom.
        scale = float(getattr(form, '_scale', getattr(form, 'DeviceDpi', 96)/96))
        zoom = float(getattr(getattr(form, 'webview', None), 'ZoomFactor', 1))
        top = round(32*scale*zoom)
        return (0, top, max(1, form.ClientSize.Width), max(1, form.ClientSize.Height-top))

    def show(self, bounds=None):
        def reveal():
            if not self._state['ready'] or self._state['disposed']:
                raise RuntimeError('Prepare o navegador integrado antes de exibir.')
            form = self.window.native
            if bounds is None:
                rectangle = self._default_rectangle()
            else:
                rectangle = tuple(bounds)
            if (len(rectangle) != 4 or any(type(value) is not int for value in rectangle) or
                    min(rectangle[:2]) < 0 or min(rectangle[2:]) < 1):
                raise ValueError('A área do navegador deve conter quatro pixels inteiros válidos.')
            x, y, width, height = rectangle
            width, height = min(width, form.ClientSize.Width-x), min(height, form.ClientSize.Height-y)
            if min(width, height) < 1:
                raise ValueError('A área do navegador está fora da janela.')
            self._bounds = (x, y, width, height)
            self._view.Location = self._types.Point(x, y)
            self._view.Size = self._types.Size(width, height)
            self._view.Visible = True
            self._view.BringToFront()
            self._state_change(visible=True)
            return self.status()
        return self._submit(reveal)

    def hide(self):
        def conceal():
            if self._view is not None and not self._state['disposed']:
                # Visible=False stops WebView2 animation frames. Playwright's
                # ordinary click then cannot finish its stability check while
                # the user browses another app page. Keep the live control
                # covered by the trusted, full-client application WebView.
                self._view.Visible = True
                self._view.SendToBack()
                self.window.native.webview.BringToFront()
            self._state_change(visible=False)
            return self.status()
        return self._submit(conceal)

    def capture_download(self, destination, *, expected_uri=None):
        # Register the Python-side capture synchronously before the adapter can
        # click MP3. No native control is touched here; native events use this
        # record only after the click reaches the STA.
        future = Future()
        try:
            target = Path(destination).resolve()
            if target.exists():
                raise FileExistsError('O arquivo temporário de destino já existe.')
            if not target.parent.is_dir():
                raise FileNotFoundError('A pasta temporária do download não existe.')
            with self._lock:
                if not self._state['ready'] or self._state['disposed']:
                    raise RuntimeError('O navegador integrado não está disponível para download.')
                if self._capture is not None:
                    raise RuntimeError('Já existe um download sendo aguardado.')
                self._capture = dict(future=future, path=target, uri=expected_uri, operation=None, handler=None,
                                     cancelled=False)
                self._state['downloading'] = True
            future.add_done_callback(lambda completed: self.cancel_download() if completed.cancelled() else None)
        except Exception as error:
            _settle(future, error=error)
        return future

    def _download_starting(self, sender, args):
        try:
            self._accept_download(args)
        except Exception as error:
            # Do not throw a Python exception across a native event boundary or
            # leave its Future pending until the adapter's download timeout.
            try:
                args.Handled, args.Cancel = True, True
            except Exception:
                pass  # The native controller may already have been disposed.
            if self._capture is not None:
                self._finish_download(self._capture, error)

    def _accept_download(self, args):
        args.Handled = True
        capture = self._capture
        operation = args.DownloadOperation
        uri = str(operation.Uri)
        if (capture is None or capture['operation'] is not None or
                not allowed_download(uri, self.qa_origin) or
                (capture['uri'] is not None and capture['uri'] != uri)):
            args.Cancel = True
            return
        if capture['path'].exists():
            args.Cancel = True
            self._finish_download(capture, FileExistsError('O arquivo temporário de destino já existe.'))
            return
        args.ResultFilePath = str(capture['path'])
        capture['operation'], capture['uri'] = operation, uri
        def changed(sender, event):
            state = str(operation.State)
            if state == 'Completed':
                self._finish_download(capture)
            elif state == 'Interrupted':
                error = (InterruptedError('Download integrado cancelado.') if capture['cancelled'] else
                         RuntimeError('Download interrompido: '+str(operation.InterruptReason)))
                self._finish_download(capture, error)
        capture['handler'] = changed
        operation.StateChanged += changed

    def _finish_download(self, capture, error=None):
        if self._capture is not capture:
            return
        self._capture = None
        if capture['operation'] is not None and capture['handler'] is not None:
            try:
                capture['operation'].StateChanged -= capture['handler']
            except Exception:
                pass
        self._state_change(downloading=False)
        future = capture['future']
        if future.done():
            return
        if error is None:
            try:
                size = capture['path'].stat().st_size
                if size <= 0:
                    raise RuntimeError('O download terminou sem um arquivo válido.')
                _settle(future, value={'path': str(capture['path']), 'uri': capture['uri'], 'bytes': size})
            except Exception as failure:
                _settle(future, error=failure)
        else:
            _settle(future, error=error)

    def _cancel_capture(self):
        capture = self._capture
        if capture is None:
            return False
        capture['cancelled'] = True
        try:
            if capture['operation'] is not None:
                capture['operation'].Cancel()
        finally:
            self._finish_download(capture, InterruptedError('Download integrado cancelado.'))
        return True

    def cancel_download(self):
        return self._submit(self._cancel_capture)

    def _disposed_event(self, sender, args):
        capture = self._capture
        if capture is not None:
            self._finish_download(capture, InterruptedError('O navegador integrado foi encerrado.'))
        self._state_change(ready=False, visible=False, disposed=True)
        if self._prepare is not None and not self._prepare.done():
            _settle(self._prepare, error=InterruptedError('O navegador integrado foi encerrado.'))

    def dispose(self):
        def release():
            if self._state['disposed']:
                return self.status()
            self._cancel_capture()
            self._state_change(ready=False, visible=False, disposed=True)
            for source, name, callback in reversed(self._handlers):
                try:
                    event = getattr(source, name)
                    event -= callback
                except Exception:
                    pass
            self._handlers.clear()
            if self._view is not None:
                self.window.native.Controls.Remove(self._view)
                self._view.Dispose()
            if self._prepare is not None and not self._prepare.done():
                _settle(self._prepare, error=InterruptedError('O navegador integrado foi encerrado.'))
            return self.status()
        return self._submit(release)
