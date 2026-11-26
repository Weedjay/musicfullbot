"""Opt-in native guest check: public pages only, no login or generation."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from musicfull.desktop import NativeHost, isolated_data


def main():
    result = dict(success=False, public_guest_only=True, credentials=False,
                  generation=False, original_data=False)
    output = ROOT / '.test-data/public-guest-probe.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='musicfull-public-guest-') as temporary, isolated_data(temporary):
        host = NativeHost(test_mode=True)

        def wait(predicate, message, timeout=25):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if predicate():
                    return
                time.sleep(.1)
            raise AssertionError(message)

        def check(current):
            js = current.window.evaluate_js
            try:
                assert current.window.events.loaded.wait(25)
                wait(lambda: js("Boolean(document.getElementById('category-grid')?.children.length > 5 && document.getElementById('startup-intro')?.hidden)"), 'Desktop not ready')
                js("document.querySelector('[data-page=musicful]').click();document.getElementById('open-integrated').click()")
                print('Checking public Musicful in the native desktop child...', flush=True)
                wait(lambda: current.embedded.status()['ready'], 'Embedded not ready', 35)
                wait(lambda: not current.services.bridge.busy, 'Connection did not finish', 65)
                snapshot = current.services.bridge.state()
                result['connection'] = dict(connected=snapshot['session']['connected'],
                                            status=snapshot['session']['status'])
                wait(lambda: current.embedded.status()['visible'], 'Native child not visible', 12)
                # Let the final connection status and ResizeObserver settle.
                time.sleep(.6)
                bounds = js("JSON.stringify((()=>{const r=document.getElementById('embedded-viewport').getBoundingClientRect();return {x:r.left,y:r.top,width:r.width,height:r.height,innerWidth,innerHeight,dpr:devicePixelRatio}})())")
                result['css_bounds'] = json.loads(bounds) if isinstance(bounds, str) else bounds
                result['native_bounds'] = current.embedded._submit(lambda: {
                    'x': current.embedded._view.Left, 'y': current.embedded._view.Top,
                    'width': current.embedded._view.Width, 'height': current.embedded._view.Height,
                    'dpi': current.window.native.DeviceDpi,
                    'client_width': current.window.native.ClientSize.Width,
                    'client_height': current.window.native.ClientSize.Height,
                    'window_scale': float(current.window.native._scale),
                    'primary_zoom': float(current.window.native.webview.ZoomFactor),
                    'same_parent': current.embedded._view.Parent == current.window.native,
                }).result(5)
                native = result['native_bounds']
                assert native['same_parent'] and native['width'] > 300 and native['height'] > 100
                assert native['x'] + native['width'] <= native['client_width']
                assert native['y'] + native['height'] <= native['client_height']
                scale = native['window_scale'] * native['primary_zoom']
                css = result['css_bounds']
                expected = [round(round(css['x']) * scale), round(round(css['y']) * scale),
                            round(int(css['width']) * scale),
                            round(int(min(css['height'], css['innerHeight']-css['y'])) * scale)]
                actual = [native[key] for key in ('x', 'y', 'width', 'height')]
                result['native_bounds_error_px'] = [abs(a-b) for a, b in zip(actual, expected)]
                assert max(result['native_bounds_error_px']) <= 2, 'Native viewport is misaligned'
                asyncio.run(inspect_guest(current, result))
                js("document.querySelector('[data-page=create]').click()")
                wait(lambda: not current.embedded.status()['visible'], 'Native child did not hide')
                js("document.querySelector('[data-page=musicful]').click()")
                wait(lambda: current.embedded.status()['visible'], 'Native child did not restore')
                result.update(success=True, native_hide_restore=True)
            except Exception as error:
                import traceback
                result.update(error=f'{type(error).__name__}: {error}', traceback=traceback.format_exc())
            finally:
                current.begin_close()

        host.run(check)
        result['worker_closed'] = not host.services.worker.thread.is_alive()
        result['native_disposed'] = host.embedded.status()['disposed']
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=True), flush=True)
    return 0 if result['success'] else 1


async def inspect_guest(host, result):
    from playwright.async_api import async_playwright
    prepared = host.embedded.prepare().result(5)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.connect_over_cdp(prepared['endpoint'], no_defaults=True, timeout=12000)
        selected = None
        for context in browser.contexts:
            for page in context.pages:
                session = await context.new_cdp_session(page)
                try:
                    identifier = (await session.send('Target.getTargetInfo'))['targetInfo']['targetId']
                finally:
                    await session.detach()
                if identifier == prepared['target_id']:
                    selected = page
        assert selected is not None
        assert await selected.evaluate('typeof window.pywebview') == 'undefined'
        result['python_bridge_absent'] = True
        await selected.locator('body').wait_for(timeout=15000)
        result['editor'] = await public_fields(selected)
        # Public sign-in page only. Never fill, click or submit authentication.
        print('Reading public account form structure; no credentials entered...', flush=True)
        await selected.goto('https://account.musicful.ai/?site_initializing=www.musicful.ai',
                            wait_until='domcontentloaded', timeout=45000)
        try:
            await selected.locator('input[type=password]:visible').wait_for(timeout=18000)
        except Exception:
            pass
        result['account'] = await public_fields(selected)


async def public_fields(page):
    return await page.evaluate("""() => ({
      title: document.title, origin: location.origin, path: location.pathname,
      inputTypes: [...document.querySelectorAll('input')].filter(x=>x.getClientRects().length).map(x=>({type:x.type,name:x.name,placeholder:x.placeholder,autocomplete:x.autocomplete,form:Boolean(x.form)})),
      buttons: [...document.querySelectorAll('button')].filter(x=>x.getClientRects().length).map(x=>({type:x.type,text:x.innerText.slice(0,120)})),
      forms: [...document.forms].map(x=>({method:x.method,action:x.getAttribute('action')})),
      heading: [...document.querySelectorAll('h1,h2')].map(x=>x.innerText).slice(0,10),
      publicText: document.body.innerText.slice(0,1200)
    })""")


if __name__ == '__main__':
    raise SystemExit(main())
