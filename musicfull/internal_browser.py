"""Trial-only CDP attachment and native downloads for the embedded Musicful tab.

The STA manager owns the WebView2. Playwright owns only its driver connection;
closing an attached context must never close the native tab or its profile.
"""
import asyncio
from concurrent.futures import Future
from pathlib import Path
import re
import time
from urllib.parse import urljoin, urlsplit

from .browser import URL
from .musicful import Musicful


DOWNLOAD_TIMEOUT = 180
DOWNLOAD_POLL = .2
PREPARE_TIMEOUT = 30
OFFICIAL_HOSTS = frozenset(('musicful.ai', 'www.musicful.ai', 'account.musicful.ai'))
ACCOUNT_LOGIN_URL = 'https://account.musicful.ai/?site_initializing=www.musicful.ai'
LOGIN_ERROR = ('Não foi possível confirmar o formulário de entrada. '
               'Abra o login dentro da aba Musicful e entre manualmente; nenhuma tentativa será repetida.')
_LOGIN_SUBMIT = re.compile(r'^\s*(?:log\s*in|sign\s*in|entrar|iniciar sess[ãa]o|acessar)\s*$', re.I)
_EMAIL = 'input[type="email"]:visible, input[autocomplete="username"]:visible, input[name="email"]:visible'
_ACCOUNT_EMAIL = _EMAIL + ', input[type="text"][placeholder="Email Address"]:visible'
_ACCOUNT_BUTTON = re.compile(r'^\s*Login\s*$', re.I)


def _future(value):
    if not isinstance(value, Future):
        raise RuntimeError('O navegador integrado não retornou uma operação válida.')
    return asyncio.wrap_future(value)


def _endpoint(value):
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or not parsed.port
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in ('', '/') or parsed.query or parsed.fragment):
            raise ValueError()
    except (TypeError, ValueError, AttributeError):
        raise RuntimeError('O endereço local do navegador integrado é inválido.') from None
    return value


class AttachedContext:
    """A release handle, deliberately without native browser ownership."""
    def __init__(self, browser, context):
        self.browser = browser
        self.context = context
        self.released = False

    async def close(self):
        # Browser.close/BrowserContext.close can destroy a CDP-owned WebView.
        # AsyncExitStack stops this worker's Playwright driver on final close;
        # the root then disposes the STA manager after the worker has finished.
        self.released = True


async def connect(playwright, embedded):
    if embedded is None:
        raise RuntimeError('O navegador integrado não está disponível nesta janela.')
    preparing = _future(embedded.prepare())
    # prepare() belongs to the native manager and is reused. A worker timeout
    # must not cancel that shared future and make every subsequent retry fail.
    preparing.add_done_callback(lambda future: future.exception() if not future.cancelled() else None)
    prepared = await asyncio.wait_for(asyncio.shield(preparing), timeout=PREPARE_TIMEOUT)
    if not isinstance(prepared, dict) or not isinstance(prepared.get('target_id'), str) or not prepared['target_id']:
        raise RuntimeError('Não foi possível identificar a aba Musicful integrada.')
    endpoint = _endpoint(prepared.get('endpoint'))
    # Playwright's default download behavior bypasses WebView2.DownloadStarting.
    # The trial's local native spike proves no_defaults preserves that event.
    browser = await playwright.chromium.connect_over_cdp(endpoint, timeout=15000, no_defaults=True)
    matches = []
    # Never choose the host's first page: its bridge-bearing desktop page is
    # present in the same WebView2 process. Match the manager's native target.
    for context in browser.contexts:
        for page in context.pages:
            session = None
            try:
                session = await context.new_cdp_session(page)
                information = await session.send('Target.getTargetInfo')
                if information.get('targetInfo', {}).get('targetId') == prepared['target_id']:
                    matches.append((context, page))
            except Exception:
                # Another page can close during enumeration. It must never be
                # substituted for the manager's exact native target.
                continue
            finally:
                if session is not None:
                    try:
                        await session.detach()
                    except Exception:
                        pass
    if len(matches) != 1:
        raise RuntimeError('A aba Musicful integrada não foi identificada de forma única. Conecte novamente.')
    context, page = matches[0]
    page.set_default_timeout(5000)
    from .site_notices import install_notice_handler
    await install_notice_handler(page)
    await page.goto(URL, wait_until='domcontentloaded', timeout=45000)
    return AttachedContext(browser, context), page


def _official_url(url):
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == 'https' and parsed.hostname in OFFICIAL_HOSTS
                and parsed.port in (None, 443) and parsed.username is None and parsed.password is None)
    except (TypeError, ValueError):
        return False


def _official_page(page):
    return _official_url(page.url)


def _account_login_page(page):
    return (_official_page(page) and urlsplit(page.url).hostname == 'account.musicful.ai'
            and urlsplit(page.url).path == '/login')


async def _ensure_login_form(page):
    if not _official_page(page):
        raise ValueError()
    passwords = page.locator('input[type="password"]:visible')
    count = await passwords.count()
    forms = await passwords.locator('xpath=ancestor::form[1]').count() if count == 1 else 0
    if count == 1 and forms == 1:
        return
    if count > 1 or forms > 1 or _account_login_page(page):
        raise ValueError()
    # Public guest DOM verified locally on 2026-11-24: this official GET
    # redirects to account.musicful.ai/login. It sends no credentials.
    await page.goto(ACCOUNT_LOGIN_URL, wait_until='domcontentloaded', timeout=30000)
    if not _account_login_page(page):
        raise ValueError()
    await page.locator('input[type="password"]:visible').wait_for(state='visible', timeout=15000)


def _unchanged_login_page(page, expected_url):
    # Locators are lazy. An official signup/reset page must not replace the
    # login document between awaits just because its hostname is still allowed.
    if page.url != expected_url or not _official_url(expected_url):
        raise ValueError()


async def _validate_login_submit(page, expected_url, form, submit):
    _unchanged_login_page(page, expected_url)
    if await form.count() != 1 or await submit.count() != 1:
        raise ValueError()
    caption = await submit.inner_text() if await submit.evaluate('(el) => el.tagName === "BUTTON"') else await submit.get_attribute('value')
    if not isinstance(caption, str) or not _LOGIN_SUBMIT.fullmatch(caption) or not await submit.is_enabled():
        raise ValueError()
    for node, attribute in ((form, 'action'), (submit, 'formaction')):
        action = await node.get_attribute(attribute)
        if action and not _official_url(urljoin(expected_url, action)):
            raise ValueError()
    _unchanged_login_page(page, expected_url)


async def _submit_login(page, email, password):
    if not isinstance(email, str) or not isinstance(password, str):
        raise ValueError()
    expected_url = page.url
    email = email.strip()
    if (not email or len(email) > 254 or '@' not in email or '\n' in email or '\r' in email
            or not password or len(password) > 4096 or not _official_url(expected_url)):
        raise ValueError()
    passwords = page.locator('input[type="password"]:visible')
    if await passwords.count() != 1:
        raise ValueError()
    form = passwords.locator('xpath=ancestor::form[1]')
    if await form.count() != 1:
        raise ValueError()
    account = _account_login_page(page)
    emails = form.locator(_ACCOUNT_EMAIL if account else _EMAIL)
    submit = form.locator('button[type="submit"]:visible, input[type="submit"]:visible')
    submit_count = await submit.count()
    if account and submit_count == 0:
        # The observed member-center DOM has a JS Login button, type=button,
        # and a text e-mail field. Allow those only on this exact official page.
        submit = form.locator('button[type="button"]:visible').filter(has_text=_ACCOUNT_BUTTON)
        submit_count = await submit.count()
    if await emails.count() != 1 or submit_count != 1:
        raise ValueError()
    # A sign-up, password reset or checkout form is not an authentication form.
    await _validate_login_submit(page, expected_url, form, submit)
    _unchanged_login_page(page, expected_url)
    await emails.fill(email, timeout=5000)
    _unchanged_login_page(page, expected_url)
    await passwords.fill(password, timeout=5000)
    _unchanged_login_page(page, expected_url)
    # Re-read the lazy locator's caption and actions after the last fill so a
    # replaced sign-up/reset submit cannot inherit the earlier validation.
    await _validate_login_submit(page, expected_url, form, submit)
    _unchanged_login_page(page, expected_url)
    await submit.click(timeout=5000)  # One explicit attempt; no retry or generation.


async def login(page, email, password):
    """Fill and submit once; suppress library exceptions containing fill values."""
    succeeded = False
    try:
        await _ensure_login_form(page)
        await _submit_login(page, email, password)
        succeeded = True
    except Exception:
        # A Playwright timeout can contain the literal password in its call log.
        # Raise after leaving the handler: no original __context__ is retained.
        pass
    finally:
        email = password = None
    if not succeeded:
        raise RuntimeError(LOGIN_ERROR) from None


class IntegratedMusicful(Musicful):
    def __init__(self, page, stop, embedded, notify=None):
        super().__init__(page, stop, notify)
        self.embedded = embedded

    async def _cancel_capture(self):
        try:
            await asyncio.wait_for(_future(self.embedded.cancel_download()), timeout=2)
        except Exception:
            pass

    async def download(self, identifier, temporary):
        row = (await self.tracks()).get(identifier)
        if row is None:
            raise RuntimeError('Faixa da execução não encontrada.')
        if self.stop.is_set():
            raise InterruptedError()
        await self.page.locator(self.config['description']).click()
        await row.locator(self.config['download']).click(timeout=5000)
        option = await self.mp3_option()
        href = await option.get_attribute('href')
        # The current menu is a div. If the site exposes a real direct link,
        # restrict the native transfer to that exact URI; never guess an API.
        expected = href if isinstance(href, str) and urlsplit(href).scheme in ('https', 'http', 'blob') else None
        target = (Path(temporary) / 'download.mp3').resolve()
        native_capture = self.embedded.capture_download(target, expected_uri=expected)
        capture = _future(native_capture)
        completed = False
        deadline = time.monotonic() + DOWNLOAD_TIMEOUT
        try:
            if native_capture.done():
                # wrap_future copies completion on the next event-loop turn.
                # Inspect the source now so a failed registration cannot click.
                native_capture.result()
                raise RuntimeError('O download integrado terminou antes da seleção MP3.')
            if self.stop.is_set():
                raise InterruptedError()
            await option.click(timeout=5000)
            while not capture.done():
                if self.stop.is_set() or time.monotonic() >= deadline:
                    raise InterruptedError('Download cancelado ou tempo excedido.')
                await asyncio.sleep(DOWNLOAD_POLL)
            result = await capture
            if self.stop.is_set():
                raise InterruptedError()
            if (not isinstance(result, dict) or Path(result.get('path', '')).resolve() != target
                    or not target.is_file() or target.stat().st_size <= 0
                    or type(result.get('bytes')) is not int or result['bytes'] != target.stat().st_size
                    or (expected is not None and result.get('uri') != expected)):
                raise RuntimeError('O download integrado não confirmou o arquivo temporário esperado.')
            completed = True
            return target, '.mp3'
        finally:
            if not completed:
                await self._cancel_capture()
            if not capture.done():
                capture.cancel()
            await asyncio.gather(capture, return_exceptions=True)
