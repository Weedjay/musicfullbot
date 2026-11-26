"""Real shared frontend geometry, with a fake native host and no network account."""
from concurrent.futures import Future
import json
from pathlib import Path
import queue
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'tests'))
from musicfull.desktop_bridge import DesktopBridge,BridgeServer
from test_trial_bridge import StoreFixture,WorkerFixture


class MusicfulWorkspaceTests(unittest.TestCase):
    def test_workspace_fills_available_area_and_returns_to_other_pages(self):
        from playwright.sync_api import sync_playwright
        from musicfull.browser import find_browser
        with tempfile.TemporaryDirectory(prefix='mf-workspace-') as temporary:
            calls=[]
            def host(name,payload):
                calls.append((name,payload));f=Future();f.set_result({'ok':True});return f
            embedded=SimpleNamespace(status=lambda:{'ready':True,'visible':False,'url':'https://www.musicful.ai/ai-music-generator/'})
            bridge=DesktopBridge(StoreFixture(temporary),WorkerFixture(),queue.Queue(),host_dispatch=host,embedded=embedded)
            server=BridgeServer(bridge).start()
            records=[]
            try:
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(executable_path=find_browser('brave'),headless=True)
                    try:
                        page=browser.new_page(reduced_motion='reduce')
                        errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                        page.goto(server.launch_url)
                        page.wait_for_selector('#startup-intro',state='hidden')
                        for theme in ('dark','light'):
                            page.evaluate('(theme)=>document.documentElement.dataset.theme=theme',theme)
                            for width,height in ((1366,768),(1093,614),(800,600),(640,360)):
                                page.set_viewport_size({'width':width,'height':height})
                                page.locator('.nav-item[data-page=musicful]').dispatch_event('click')
                                page.wait_for_timeout(150)
                                rect=page.locator('#embedded-viewport').bounding_box()
                                self.assertIsNotNone(rect)
                                self.assertGreater(rect['width'],width*.65)
                                self.assertLessEqual(rect['y'],86)
                                self.assertAlmostEqual(rect['y']+rect['height'],height-27,delta=2)
                                self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),width)
                                self.assertLessEqual(page.evaluate('document.documentElement.scrollHeight'),height)
                                self.assertEqual(page.locator('iframe').count(),0)
                                self.assertFalse(page.locator('.topbar').is_visible())
                                self.assertFalse(page.locator('.workspace-footer').is_visible())
                                self.assertTrue(all(page.locator('#'+id).is_visible() for id in ('open-integrated','toggle-account')))
                                show=[payload['bounds'] for name,payload in calls if name=='musicful.show'][-1]
                                self.assertAlmostEqual(show['height'],rect['height'],delta=1)
                                records.append({'theme':theme,'size':[width,height],'native_css_bounds':show})
                                page.locator('#toggle-account').click();page.wait_for_timeout(100)
                                self.assertTrue(page.locator('#integrated-account').is_visible())
                                drawer=page.locator('#integrated-account').bounding_box()
                                self.assertLessEqual(drawer['y']+drawer['height'],height-27)
                                page.locator('#toggle-account').click();page.wait_for_timeout(100)
                                if width<=760:
                                    page.locator('#musicful-menu-toggle').click();page.wait_for_timeout(100)
                                    self.assertEqual(calls[-1][0],'musicful.hide')
                                    page.locator('.nav-item[data-page=create]').click()
                                else: page.locator('.musicful-back').click()
                                self.assertTrue(page.locator('#page-create').is_visible())
                                self.assertTrue(page.locator('.topbar').is_visible())
                                self.assertTrue(page.locator('.workspace-footer').is_visible())
                        self.assertEqual(errors,[])
                    finally:browser.close()
            finally:server.close()
            output=ROOT/'.test-data/musicful-workspace.json';output.parent.mkdir(exist_ok=True)
            output.write_text(json.dumps({'success':True,'live_musicful':False,'measurements':records},indent=2),encoding='utf-8')

if __name__=='__main__':unittest.main()
