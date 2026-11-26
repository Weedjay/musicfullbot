"""Native local-only CSS-to-client-pixel measurements, without Musicful/login."""
import ctypes
from ctypes import wintypes
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from musicfull.embedded import EmbeddedMusicful
from musicfull.desktop import NativeHost


HTML = '''<!doctype html><html><head><style>
html,body{margin:0;height:100%;overflow:hidden;background:white;font-family:Arial}
#placeholder{position:fixed;left:20vw;top:32vh;width:70vw;height:55vh;background:#F01040}
</style></head><body><h1>Local DPI fixture — no network</h1><div id="placeholder"></div></body></html>'''


def main():
    import webview
    from PIL import Image, ImageChops
    result = {'success': False, 'musicful': False, 'credentials': False, 'measurements': []}
    folder = Path(__file__).resolve().parents[1]/'.test-data/dpi-spike'
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='musicfull-dpi-spike-') as temporary:
        window = webview.create_window('MusicFull — local DPI fixture', html=HTML,
            width=1440, height=880, frameless=True, easy_drag=False)
        embedded = EmbeddedMusicful(window, Path(temporary)/'data')
        host = NativeHost(test_mode=True)
        host.window, host.embedded = window, embedded

        def check():
            try:
                assert window.events.loaded.wait(20)
                embedded.prepare().result(25)
                from System.IO import MemoryStream
                from Microsoft.Web.WebView2.Core import CoreWebView2CapturePreviewImageFormat
                from System.Drawing import Point
                user = ctypes.WinDLL('user32', use_last_error=True)
                user.GetDpiForWindow.argtypes, user.GetDpiForWindow.restype = [wintypes.HWND], wintypes.UINT
                primary = window.native.webview

                def native():
                    dpi = int(user.GetDpiForWindow(window.native.Handle.ToInt64()))
                    origin = primary.PointToScreen(Point(0, 0))
                    form_origin = window.native.PointToScreen(Point(0, 0))
                    return {'form_client': [window.native.ClientSize.Width, window.native.ClientSize.Height],
                        'main_client': [primary.ClientSize.Width, primary.ClientSize.Height],
                        'main_client_offset': [origin.X-form_origin.X, origin.Y-form_origin.Y],
                        'device_dpi_form': window.native.DeviceDpi, 'device_dpi_main': primary.DeviceDpi,
                        'get_dpi_for_window': dpi, 'pywebview_scale': float(window.native._scale),
                        'zoom': float(primary.ZoomFactor)}

                def capture(name):
                    stream = MemoryStream()
                    task = embedded._submit(lambda: primary.CoreWebView2.CapturePreviewAsync(
                        CoreWebView2CapturePreviewImageFormat.Png, stream)).result(5)
                    assert task.Wait(10000), 'CapturePreview timeout'
                    content = bytes(stream.ToArray()); stream.Dispose()
                    path = folder/(name+'.png'); path.write_bytes(content)
                    image = Image.open(BytesIO(content)).convert('RGB')
                    r, g, b = image.split()
                    mask = ImageChops.multiply(r.point(lambda x: 255 if x > 225 else 0),
                        ImageChops.multiply(g.point(lambda x: 255 if x < 50 else 0), b.point(lambda x: 255 if 40 < x < 90 else 0)))
                    bounds = mask.getbbox()
                    assert bounds, 'DOM marker not present in native image'
                    return list(image.size), [bounds[0], bounds[1], bounds[2]-bounds[0], bounds[3]-bounds[1]]

                for zoom in (1.0, 1.25):
                    embedded.hide().result(5)
                    embedded._submit(lambda: setattr(primary, 'ZoomFactor', zoom)).result(5)
                    time.sleep(.3)
                    dom = window.evaluate_js("""(()=>{const r=document.getElementById('placeholder').getBoundingClientRect();
                        return {innerWidth,innerHeight,dpr:devicePixelRatio,x:r.x,y:r.y,width:r.width,height:r.height}})()""")
                    metrics = embedded._submit(native).result(5)
                    image_size, marker = capture('primary-zoom-'+str(zoom))
                    css = [dom[key] for key in ('x', 'y', 'width', 'height')]
                    old_scale = metrics['device_dpi_form']/96
                    new_scale = metrics['get_dpi_for_window']/96*metrics['zoom']
                    wrong = [round(value*old_scale) for value in css]
                    correct = [round(value*new_scale) for value in css]
                    offset = metrics['main_client_offset']
                    correct[0] += offset[0]; correct[1] += offset[1]
                    embedded.show(tuple(wrong)).result(5)
                    actual_wrong = embedded._submit(lambda: [embedded._view.Left, embedded._view.Top,
                        embedded._view.Width, embedded._view.Height]).result(5)
                    action = embedded._submit(lambda: host._execute('musicful.show', {'bounds':
                        {key: dom[key] for key in ('x', 'y', 'width', 'height')}})).result(5)
                    action.result(5)
                    actual_correct = embedded._submit(lambda: [embedded._view.Left, embedded._view.Top,
                        embedded._view.Width, embedded._view.Height]).result(5)
                    expected = [marker[0]+offset[0], marker[1]+offset[1], marker[2], marker[3]]
                    error = [abs(a-b) for a,b in zip(actual_correct, expected)]
                    assert max(error) <= 2, {'error': error, 'actual': actual_correct, 'marker': expected}
                    result['measurements'].append({'dom': dom, 'native': metrics, 'native_image_size': image_size,
                        'production_host_action': 'NativeHost._execute(musicful.show)',
                        'marker_physical_rect': expected, 'old_conversion_rect': actual_wrong,
                        'corrected_rect': actual_correct, 'corrected_errors_px': error,
                        'inferred_scale_x': metrics['main_client'][0]/dom['innerWidth'],
                        'inferred_scale_y': metrics['main_client'][1]/dom['innerHeight']})
                result['success'] = True
            except Exception as error:
                import traceback
                result.update(error=str(error), traceback=traceback.format_exc())
            finally:
                try: embedded.dispose().result(10)
                except Exception as error: result['dispose_error'] = str(error)
                host._completion.shutdown(wait=True, cancel_futures=True)
                window.destroy()
        webview.start(check, gui='edgechromium', debug=False, private_mode=True,
                      storage_path=str(Path(temporary)/'shell-profile'))
    (folder/'report.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))
    return 0 if result['success'] else 1


if __name__ == '__main__': raise SystemExit(main())
