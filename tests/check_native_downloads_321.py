"""Explicit native-only QA: child WebView2/CDP and local MP3, no Musicful."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import asyncio
import json
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import threading
import time
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from musicfull.embedded import EmbeddedMusicful
from musicfull.downloads import validate_audio


def main():
    import imageio_ffmpeg
    from playwright.async_api import async_playwright
    import webview
    result = dict(success=False, live_musicful=False, credentials=False, credits=False)
    output = Path(__file__).resolve().parents[1]/'.test-data/native-downloads-3.2.1.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='musicfull-embedded-spike-') as temporary:
        root = Path(temporary)
        with wave.open(str(root/'silence.wav'), 'wb') as audio:
            audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(8000)
            audio.writeframes(b'\0'*16000)
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-i', str(root/'silence.wav'),
            '-codec:a', 'libmp3lame', str(root/'fixture.mp3')], check=True, creationflags=0x08000000)
        fixture = (root/'fixture.mp3').read_bytes()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                if self.path == '/slow.mp3':
                    self.send_response(200); self.send_header('Content-Type', 'audio/mpeg')
                    self.send_header('Content-Disposition', 'attachment; filename="slow.mp3"')
                    self.send_header('Content-Length', str(len(fixture)*12000)); self.end_headers()
                    try:
                        for _ in range(300):
                            self.wfile.write(fixture*40); self.wfile.flush(); time.sleep(.04)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        pass
                    return
                if self.path == '/fixture.mp3':
                    content = fixture
                    self.send_response(200); self.send_header('Content-Type', 'audio/mpeg')
                    self.send_header('Content-Disposition', 'attachment; filename="fixture.mp3"')
                else:
                    content = b'''<html><body><h1>Embedded local-only fixture</h1><a id="download" href="/fixture.mp3" download>MP3</a>
                      <button id="blob-download">Blob MP3</button><script>document.getElementById('blob-download').onclick=async()=>{
                      const response=await fetch('/fixture.mp3');const blob=await response.blob();
                      const link=document.createElement('a');link.download='blob.mp3';link.href=URL.createObjectURL(blob);
                      document.body.append(link);link.click();link.remove();};</script></body></html>'''
                    self.send_response(200); self.send_header('Content-Type', 'text/html')
                self.send_header('Content-Length', str(len(content))); self.end_headers(); self.wfile.write(content)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        origin = 'http://127.0.0.1:'+str(server.server_port)
        window = webview.create_window('MusicFull trial — local embedded QA', html='<h1>Local host shell</h1>',
                                      width=1200, height=850)
        embedded = EmbeddedMusicful(window, root/'data', qa_origin=origin)

        async def run_checks():
            try:
                assert window.events.loaded.wait(20)
                prepared = embedded.prepare().result(25)
                print('Native prepared', flush=True)
                result['native_events'] = []
                def navigation(sender, args):
                    result['native_events'].append({'event': 'navigation', 'uri': str(args.Uri), 'cancel': bool(args.Cancel)})
                def download_started(sender, args):
                    result['native_events'].append({'event': 'download', 'uri': str(args.DownloadOperation.Uri), 'cancel': bool(args.Cancel)})
                embedded._submit(lambda: embedded._subscribe(embedded._core, 'NavigationStarting', navigation)).result(5)
                embedded._submit(lambda: embedded._subscribe(embedded._core, 'DownloadStarting', download_started)).result(5)
                assert embedded.prepare().result(1) == prepared
                async with async_playwright() as playwright:
                    browser = await playwright.chromium.connect_over_cdp(prepared['endpoint'], timeout=12000, no_defaults=True)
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
                    await selected.goto(origin, wait_until='domcontentloaded')
                    embedded.show((40, 80, 1000, 640)).result(5)
                    assert embedded._submit(lambda: embedded._view.Parent == window.native).result(5)
                    assert await selected.evaluate('typeof window.pywebview') == 'undefined'
                    embedded.hide().result(5)
                    capture = embedded.capture_download(root/'native.mp3', expected_uri=origin+'/fixture.mp3')
                    assert embedded._capture is not None  # Armed before any click.
                    await selected.click('#download', no_wait_after=True)
                    captured = await asyncio.wait_for(asyncio.wrap_future(capture), 15)
                    assert Path(captured['path']).read_bytes() == fixture
                    assert captured['bytes'] == len(fixture)
                    validate_audio(Path(captured['path']), threading.Event(), expected_format='mp3')
                    print('Native attachment and FFmpeg passed', flush=True)
                    blob = embedded.capture_download(root/'blob.mp3')
                    await selected.click('#blob-download', no_wait_after=True)
                    blob_result = await asyncio.wait_for(asyncio.wrap_future(blob), 15)
                    assert Path(blob_result['path']).read_bytes() == fixture
                    validate_audio(Path(blob_result['path']), threading.Event(), expected_format='mp3')
                    print('Native blob and FFmpeg passed', flush=True)
                    cancel_dir = root/'cancel-active'; cancel_dir.mkdir()
                    slow = embedded.capture_download(cancel_dir/'slow.mp3', expected_uri=origin+'/slow.mp3')
                    await selected.evaluate("document.getElementById('download').href='/slow.mp3'")
                    await selected.click('#download', no_wait_after=True)
                    deadline = time.monotonic()+6
                    while time.monotonic() < deadline:
                        received = embedded._submit(lambda: embedded._capture['operation'].BytesReceived
                            if embedded._capture and embedded._capture['operation'] is not None else 0).result(3)
                        if received > 0: break
                        await asyncio.sleep(.04)
                    assert received > 0, 'A transferência lenta não começou.'
                    assert await asyncio.wait_for(asyncio.wrap_future(embedded.cancel_download()), 5)
                    try:
                        await asyncio.wait_for(asyncio.wrap_future(slow), 5)
                    except InterruptedError:
                        pass
                    else:
                        raise AssertionError('O download ativo cancelado retornou sucesso.')
                    shutil.rmtree(cancel_dir)  # Must not retain an open .crdownload handle.
                    embedded.hide().result(5)
                    assert not embedded.status()['visible']
                    pending = embedded.capture_download(root/'cancel.mp3')
                    assert embedded.cancel_download().result(5)
                    try:
                        pending.result(1)
                    except InterruptedError:
                        pass
                    else:
                        raise AssertionError('A captura cancelada não foi interrompida.')
                    result.update(success=True, native_child=True, exact_target=True, native_download=True,
                                  connect_no_defaults=True,
                                  blob_download=True, ffmpeg_validated=True, active_cancel_files_unlocked=True,
                                  bytes=len(fixture), python_bridge_absent=True, cancel_capture=True,
                                  status=embedded.status())
            except Exception as error:
                import traceback
                result.update(error=str(error), traceback=traceback.format_exc())
            finally:
                try:
                    embedded.dispose().result(8)
                    result['disposed'] = embedded.status()['disposed']
                except Exception as error:
                    result['dispose_error'] = str(error)
                window.destroy()
        def check():
            asyncio.run(run_checks())
        try:
            webview.start(check, gui='edgechromium', debug=False, private_mode=True,
                          storage_path=str(root/'shell-profile'))
        finally:
            server.shutdown(); server.server_close()
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
