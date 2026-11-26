"""Real production host with disposable data; no site/login/generation."""
import json
from pathlib import Path
import sys
import tempfile
import time
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from musicfull.desktop import NativeHost, isolated_data

def main():
    result = {'success':False,'live_musicful':False,'sizes':[]}
    # Persistent-mode WebView2 may release its metrics file after Form closes.
    # This is disposable QA data, never the production browser profile.
    with tempfile.TemporaryDirectory(prefix='mf-screen-',ignore_cleanup_errors=True) as temporary, isolated_data(temporary):
        host=NativeHost(test_mode=False)
        def check(h):
            try:
                assert h.window.events.loaded.wait(25)
                deadline=time.monotonic()+25
                while not h.window.evaluate_js("Boolean(document.getElementById('startup-intro')?.hidden)"):
                    assert time.monotonic()<deadline
                    time.sleep(.1)
                def measure():
                    from System.Windows.Forms import Screen
                    f=h.window.native; s=Screen.FromControl(f)
                    return {'window':[f.Left,f.Top,f.Width,f.Height],
                            'screen':[s.Bounds.X,s.Bounds.Y,s.Bounds.Width,s.Bounds.Height],
                            'fullscreen':bool(f.is_fullscreen)}
                result['startup']=h.embedded._submit(measure).result(5)
                assert result['startup']['fullscreen'] and result['startup']['window']==result['startup']['screen']
                h.dispatch('window.maximize',{}).result(8)
                assert not h.window.native.is_fullscreen
                for width,height in ((640,360),(800,450),(1024,600),(1366,768)):
                    h.window.resize(width,height); time.sleep(.2)
                    for page in ('create','musicful','library','history','diagnostics','settings','about'):
                        h.window.evaluate_js(f"document.querySelector('.nav-item[data-page={page}]').click()")
                        assert h.window.evaluate_js('document.documentElement.scrollWidth <= innerWidth'), (width,height,page)
                    result['sizes'].append([width,height])
                h.dispatch('window.maximize',{}).result(8)
                result['reentered']=h.embedded._submit(measure).result(5)
                assert result['reentered']['window']==result['reentered']['screen']
                result['success']=True
            except Exception as error:
                import traceback
                result.update(error=str(error),traceback=traceback.format_exc())
            finally: h.begin_close()
        host.run(check)
    (ROOT/'.test-data/fullscreen-host.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result)); return 0 if result['success'] else 1
if __name__=='__main__': raise SystemExit(main())
