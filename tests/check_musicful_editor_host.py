"""Real desktop + public Musicful preparation; no account or generation."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from musicfull.desktop import NativeHost,isolated_data
from musicfull.musicful import Musicful

def main():
    result={'success':False,'generation':False,'login':False,'checks':[]}
    with tempfile.TemporaryDirectory(prefix='mf-host-editor-',ignore_cleanup_errors=True) as temporary,isolated_data(temporary):
        host=NativeHost(test_mode=True)
        def wait(predicate,message,seconds=35):
            until=time.monotonic()+seconds
            while time.monotonic()<until:
                if predicate():return
                time.sleep(.1)
            raise AssertionError(message)
        def check(h):
            try:
                assert h.window.events.loaded.wait(25)
                wait(lambda:h.window.evaluate_js("Boolean(document.getElementById('startup-intro')?.hidden)"),'Intro did not release')
                h.window.evaluate_js("document.querySelector('[data-page=musicful]').click();document.getElementById('open-integrated').click()")
                wait(lambda:h.embedded.status()['ready'],'Native Musicful not ready')
                wait(lambda:not h.services.bridge.busy,'Connect did not finish',60)
                wait(lambda:h.embedded.status()['visible'],'Native Musicful not shown')
                asyncio.run(inspect(h,result))
                result['success']=True
            except Exception as error:
                import traceback
                result.update(error=str(error),traceback=traceback.format_exc())
            finally:h.begin_close()
        host.run(check)
    (ROOT/'.test-data/musicful-editor-host.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=True));return 0 if result['success'] else 1

async def inspect(h,result):
    from playwright.async_api import async_playwright
    info=h.embedded.prepare().result(2)
    async with async_playwright() as pw:
        browser=await pw.chromium.connect_over_cdp(info['endpoint'],no_defaults=True)
        page=None
        for context in browser.contexts:
            for candidate in context.pages:
                session=await context.new_cdp_session(candidate)
                ident=(await session.send('Target.getTargetInfo'))['targetInfo']['targetId'];await session.detach()
                if ident==info['target_id']:page=candidate
        assert page
        adapter=Musicful(page,threading.Event())
        await adapter.apply_prompt('Soft piano, peaceful instrumental')
        result['promotion_closed']=await page.locator('.holiday-sale-banner:visible').count()==0
        assert result['promotion_closed']
        for width,height in ((1366,768),(1093,614),(800,600),(640,360)):
            # Set OFF using the visible normal-size editor before testing the
            # resized actual workspace; reset through the real site's switch.
            h.window.resize(1440,900);await asyncio.sleep(.3)
            switch=page.locator(adapter.config['instrumental'])
            if await switch.is_checked():await page.locator(adapter.config['instrumental_toggle']).click()
            assert not await switch.is_checked()
            h.window.resize(width,height);await asyncio.sleep(.5)
            await adapter.apply_prompt('Soft piano, peaceful instrumental')
            assert await adapter.editor_matches('Soft piano, peaceful instrumental')
            geometry=await page.evaluate('({width:innerWidth,height:innerHeight})')
            result['checks'].append({'window':[width,height],'site':geometry,'prepared':True})
        h.window.evaluate_js("document.querySelector('[data-page=create]').click()")
        await asyncio.sleep(.3)
        await adapter.apply_prompt('Soft piano, peaceful instrumental')
        assert await adapter.editor_matches('Soft piano, peaceful instrumental')
        assert not h.embedded.status()['visible']
        result['background_preparation']=True

if __name__=='__main__':raise SystemExit(main())
