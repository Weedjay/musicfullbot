"""Native regression: ordinary CDP clicks while the website is behind the UI."""
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from musicfull.embedded import EmbeddedMusicful

def main():
    import webview
    from playwright.async_api import async_playwright
    result = {'success': False, 'live_musicful': False, 'credentials': False}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_GET(self):
            data = b'<body><button id="generate" onclick="window.count=(window.count||0)+1">Local fixture</button></body>'
            self.send_response(200); self.send_header('Content-Type','text/html'); self.end_headers(); self.wfile.write(data)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f'http://127.0.0.1:{server.server_port}'
    with tempfile.TemporaryDirectory(prefix='mf-tabs-') as temporary:
        window = webview.create_window('MusicFull local tab regression', html='<h1>Application interface</h1>', width=1100,height=740,frameless=True,fullscreen=True)
        manager = EmbeddedMusicful(window, Path(temporary), qa_origin=origin)
        async def check():
            try:
                assert window.events.loaded.wait(20)
                prepared = manager.prepare().result(25)
                async with async_playwright() as pw:
                    browser = await pw.chromium.connect_over_cdp(prepared['endpoint'], no_defaults=True)
                    page = None
                    for context in browser.contexts:
                        for candidate in context.pages:
                            s = await context.new_cdp_session(candidate)
                            identity = (await s.send('Target.getTargetInfo'))['targetInfo']['targetId']; await s.detach()
                            if identity == prepared['target_id']: page = candidate
                    assert page
                    await page.goto(origin)
                    # Connect may complete after the user has left Musicful.
                    await page.locator('#generate').click(timeout=3000)
                    result['before_first_show_click'] = True
                    manager.show((100,150,800,450)).result(5)
                    await page.locator('#generate').click(timeout=3000)
                    # Prove the reported regression using the former policy.
                    manager._submit(lambda: setattr(manager._view,'Visible',False)).result(5)
                    try:
                        await page.locator('#generate').click(timeout=1000)
                        result['old_hide_click_failed'] = False
                    except Exception:
                        result['old_hide_click_failed'] = True
                    for _ in range(5):
                        manager.show((100,150,800,450)).result(5)
                        manager.hide().result(5)
                        await page.locator('#generate').click(timeout=3000)
                    result['parked_clicks'] = await page.evaluate('window.count')
                    result['visibility'] = await page.evaluate('document.visibilityState')
                    assert result['old_hide_click_failed'] and result['parked_clicks'] == 7
                    assert not manager.status()['visible']
                    assert manager._submit(lambda: manager._view.Visible and window.native.Controls.GetChildIndex(window.native.webview) < window.native.Controls.GetChildIndex(manager._view)).result(5)
                    def bounds():
                        from System.Windows.Forms import Screen
                        f=window.native; screen=Screen.FromControl(f)
                        return {'window':[f.Bounds.X,f.Bounds.Y,f.Bounds.Width,f.Bounds.Height],
                                'screen':[screen.Bounds.X,screen.Bounds.Y,screen.Bounds.Width,screen.Bounds.Height]}
                    result['fullscreen'] = manager._submit(bounds).result(5)
                    assert result['fullscreen']['window'] == result['fullscreen']['screen']
                    window.minimize()
                    await asyncio.sleep(1)
                    try:
                        for _ in range(15):
                            await page.locator('#generate').click(timeout=3000)
                            await asyncio.sleep(.5)
                        result['minimized_click'] = True
                        result['still_minimized'] = manager._submit(lambda: str(window.native.WindowState)=='Minimized').result(5)
                        assert result['still_minimized']
                    except Exception as error:
                        result['minimized_click'] = False
                        result['minimized_error'] = str(error)[:250]
                    window.restore()
                    assert result['minimized_click']
                    result['success'] = True
            except Exception as error:
                import traceback
                result.update(error=str(error),traceback=traceback.format_exc())
            finally:
                manager.dispose().result(10); window.destroy()
        webview.start(lambda: asyncio.run(check()),gui='edgechromium',private_mode=True,storage_path=str(Path(temporary)/'shell'))
    server.shutdown(); server.server_close()
    output = ROOT/'.test-data/tab-background.json'; output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(result,indent=2),encoding='utf-8'); print(json.dumps(result))
    return 0 if result['success'] else 1

if __name__ == '__main__': raise SystemExit(main())
