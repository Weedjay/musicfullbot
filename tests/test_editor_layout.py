"""Real browser hit-testing against a local fixture, never a Musicful account.

The official-looking URL is fulfilled locally. Every other request is aborted;
no remote website, browser profile, login, song or credit is used.
"""
import asyncio
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, patch

from musicfull.musicful import Musicful


URL = 'https://www.musicful.ai/ai-music-generator/'
PROMPT = 'Warm piano, relaxed instrumental, 80 BPM'
HTML = r'''<!doctype html><html><head><style>
*{box-sizing:border-box}html,body{margin:0;width:100%;height:100%;overflow:hidden}
.basic-form{position:relative;width:100%;height:100%;overflow:hidden}
.functional-tabs__button{position:absolute;left:20px;top:20px;width:100px;height:30px}
.basic-form-description{position:absolute;left:20px;right:20px;top:70px}
textarea{width:100%;height:100px}
.instrumental-switch{position:absolute;left:24px;top:333px;width:32px;height:32px;background:#ccc}
.instrumental-switch input{position:absolute;opacity:0;width:1px;height:1px;margin:0}
.el-switch__core{display:block;width:32px;height:32px;background:#888}
.basic-form-submit-box{position:absolute;z-index:10;left:0;right:0;bottom:0;height:80px;background:#eee}
.basic-form-infringement-tips{height:54px;padding:5px 20px;background:#ddd}
.basic-form-submit{display:block;height:26px;width:100%}
.unfamiliar-modal{position:fixed;inset:0;z-index:50;background:#3338}
</style></head><body><div class="basic-form">
<button class="functional-tabs__button" aria-pressed="true">Simple</button>
<div class="basic-form-description"><textarea class="el-textarea__inner" maxlength="200"></textarea></div>
<div class="instrumental-switch"><input type="checkbox" role="switch" aria-checked="false"><span class="el-switch__core"></span></div>
<div class="basic-form-submit-box"><div class="basic-form-infringement-tips">Local fixture footer notice</div><button type="button" class="basic-form-submit">Create Song</button></div>
</div><script>
window.qa={space:0,enter:0,toggles:0,creates:0,invalidCreates:0};
window.rejectInstrumental=false;window.rejectDescription=false;
window.modelChecked=false;
const input=document.querySelector('[role=switch]');
const wrapper=document.querySelector('.instrumental-switch');
const description=document.querySelector('textarea');
// Element Plus: controlled state, parent click.prevent, change handler and
// keydown.enter handler. A plain native Space toggle is not its Enter path.
function sync(){input.checked=window.modelChecked;input.setAttribute('aria-checked',String(window.modelChecked));}
function handleChange(){
 window.qa.toggles++;
 window.modelChecked=window.rejectInstrumental?false:!window.modelChecked;
 input.setAttribute('aria-checked',String(window.modelChecked));
 Promise.resolve().then(sync);
}
function switchValue(){if(!input.disabled)handleChange();}
input.addEventListener('keydown',event=>{
 if(event.code==='Space')window.qa.space++;
 if(event.key==='Enter'){window.qa.enter++;switchValue();}
});
wrapper.addEventListener('click',event=>{event.preventDefault();switchValue();});
input.addEventListener('change',handleChange);
description.addEventListener('input',()=>{if(window.rejectDescription)description.value='Site replaced the description';});
document.querySelector('.basic-form-submit').addEventListener('click',()=>{
 window.qa.creates++;
 if(!input.checked||input.getAttribute('aria-checked')!=='true'||description.value!==window.expectedPrompt)
   window.qa.invalidCreates++;
});
</script></body></html>'''

BANNER = r'''<script>window.bannerQa={closed:0,cta:0};</script>
<section class="holiday-sale-banner" role="region" aria-label="Black Friday Deal"
 style="position:fixed;top:0;left:0;right:0;height:45px;background:#000;color:#fff;z-index:40">
 <button type="button" class="holiday-sale-banner__dismiss" aria-label="Close"
 onclick="window.bannerQa.closed++;this.closest('.holiday-sale-banner').remove()">X</button>
 <button type="button" class="holiday-sale-banner__cta" onclick="window.bannerQa.cta++">Get the Deal</button>
</section>'''


class PreparationClock:
    def __init__(self): self.now = 0
    def monotonic(self): return self.now
    async def pause(self, seconds):
        self.now += seconds
        await asyncio.sleep(.01)  # Allow actual browser input/reactive callbacks.


class EditorLayoutTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from musicfull.browser import find_browser
        from playwright.async_api import async_playwright
        try:
            executable = find_browser('brave')
        except FileNotFoundError:
            try: executable = find_browser('chrome')
            except FileNotFoundError: self.skipTest('An installed Chromium browser is required for local DOM QA.')
        self.temporary = tempfile.TemporaryDirectory(prefix='mf-editor-layout-')
        self.addCleanup(self.temporary.cleanup)
        self.playwright = await async_playwright().start()
        self.addAsyncCleanup(self.playwright.stop)
        self.browser = await self.playwright.chromium.launch(executable_path=executable, headless=True,
            args=['--disable-background-networking','--no-first-run','--disable-default-apps'])
        self.addAsyncCleanup(self.browser.close)
        self.context = await self.browser.new_context(viewport={'width':840,'height':380},service_workers='block')
        self.unexpected_requests = []
        self.fixture_urls = {URL}
        self.fixture_html = HTML
        async def route(request):
            if request.request.url in self.fixture_urls:
                await request.fulfill(status=200,content_type='text/html',body=self.fixture_html)
            else:
                self.unexpected_requests.append(request.request.url)
                await request.abort()
        await self.context.route('**/*',route)
        self.page = await self.context.new_page()
        self.page.set_default_timeout(250)
        from musicfull.site_notices import install_notice_handler
        await install_notice_handler(self.page)
        await self.page.goto(URL)
        await self.page.evaluate('(prompt)=>window.expectedPrompt=prompt',PROMPT)
        self.adapter = Musicful(self.page,threading.Event())
        self.adapter.journal = Path(self.temporary.name)/'pending.json'
        self.adapter.wait_existing_generations = AsyncMock()
        self.adapter.tracks = AsyncMock(return_value={})
        self.adapter.wait_generation = AsyncMock(return_value=['101','102'])
        self.clock = PreparationClock()
        self.adapter.pause = self.clock.pause

    async def events(self):
        return await self.page.evaluate('window.qa')

    async def generate(self):
        with patch('musicfull.musicful.time',self.clock):
            return await self.adapter.generate(PROMPT)

    async def assert_blocked(self):
        with self.assertRaises(RuntimeError):
            await self.generate()
        self.assertEqual((await self.events())['creates'],0)
        self.assertFalse(self.adapter.journal.exists())
        self.adapter.wait_generation.assert_not_awaited()

    async def test_known_sticky_footer_uses_keyboard_and_submits_exactly_once(self):
        blocker = await self.page.locator('.instrumental-switch').evaluate('''el=>{
          const r=el.getBoundingClientRect();return document.elementFromPoint(r.x+r.width/2,r.y+r.height/2).className;}''')
        self.assertEqual(blocker,'basic-form-infringement-tips')
        self.assertEqual(await self.generate(),['101','102'])
        events = await self.events()
        self.assertEqual(events,{'space':0,'enter':1,'toggles':1,'creates':1,'invalidCreates':0})
        self.assertTrue(await self.page.locator('[role=switch]').is_checked())
        self.adapter.wait_generation.assert_awaited_once()
        self.assertEqual(self.unexpected_requests,[])

    async def test_unknown_modal_does_not_receive_keyboard_or_generate(self):
        await self.page.evaluate('''()=>{
          window.unknownClosed=0;
          const modal=document.createElement('div');modal.className='unfamiliar-modal el-overlay';
          modal.setAttribute('role','dialog');modal.setAttribute('aria-modal','true');
          modal.textContent='Unrecognized notice';
          const close=document.createElement('button');close.type='button';
          close.className='el-dialog__headerbtn';close.setAttribute('aria-label','Close');close.textContent='X';
          close.onclick=()=>{window.unknownClosed++;modal.remove();};
          modal.append(close);document.body.append(modal);}''')
        await self.page.wait_for_timeout(180)
        await self.assert_blocked()
        events = await self.events()
        self.assertEqual(events['space'],0)
        self.assertEqual(events['enter'],0)
        self.assertEqual(events['toggles'],0)
        self.assertTrue(await self.page.locator('.unfamiliar-modal').is_visible())
        self.assertEqual(await self.page.evaluate('window.unknownClosed'),0)

    async def test_known_sale_banner_closes_only_its_exact_dismiss_button(self):
        self.fixture_html = HTML.replace('<body>','<body>'+BANNER)
        await self.page.reload()
        await self.page.wait_for_function('window.bannerQa.closed===1',timeout=1500)
        self.assertEqual(await self.page.locator('.holiday-sale-banner').count(),0)
        self.assertEqual(await self.page.evaluate('window.bannerQa'),{'closed':1,'cta':0})
        self.assertEqual((await self.events())['creates'],0)

    async def test_account_host_does_not_dismiss_same_banner_markup(self):
        account='https://account.musicful.ai/login'
        self.fixture_urls.add(account)
        self.fixture_html = HTML.replace('<body>','<body>'+BANNER)
        await self.page.goto(account)
        await self.page.wait_for_timeout(650)
        self.assertTrue(await self.page.locator('.holiday-sale-banner').is_visible())
        self.assertEqual(await self.page.evaluate('window.bannerQa'),{'closed':0,'cta':0})

    async def test_sale_banner_pre_hydration_attempts_are_bounded(self):
        # The optional button can precede hydration. Its handler here stays
        # connected after each click so only the bounded retry policy ends it.
        banner=BANNER.replace(";this.closest('.holiday-sale-banner').remove()",'')
        self.fixture_html = HTML.replace('<body>','<body>'+banner)
        await self.page.reload()
        await self.page.wait_for_function('window.bannerQa.closed===3',timeout=2000)
        await self.page.wait_for_timeout(550)
        self.assertEqual(await self.page.evaluate('window.bannerQa'),{'closed':3,'cta':0})

    async def test_disabled_switch_does_not_toggle_or_generate(self):
        await self.page.locator('[role=switch]').evaluate('el=>el.disabled=true')
        await self.assert_blocked()
        self.assertEqual((await self.events())['space'],0)
        self.assertEqual((await self.events())['enter'],0)
        self.assertEqual((await self.events())['toggles'],0)

    async def test_already_on_switch_is_not_flipped_off(self):
        await self.page.locator('[role=switch]').evaluate("el=>{window.modelChecked=true;el.checked=true;el.setAttribute('aria-checked','true')}")
        await self.generate()
        self.assertEqual(await self.events(),{'space':0,'enter':0,'toggles':0,'creates':1,'invalidCreates':0})

    async def test_reactive_description_replacement_prevents_submission(self):
        await self.page.evaluate('window.rejectDescription=true')
        await self.assert_blocked()

    async def test_reactive_switch_reset_prevents_submission(self):
        await self.page.evaluate('window.rejectInstrumental=true')
        await self.assert_blocked()

    async def test_incoherent_native_and_aria_state_is_not_toggled(self):
        for checked,aria in ((False,'true'),(True,'false')):
            with self.subTest(checked=checked,aria=aria):
                await self.page.reload()
                await self.page.evaluate('(prompt)=>window.expectedPrompt=prompt',PROMPT)
                await self.page.locator('[role=switch]').evaluate('''(el,state)=>{
                  el.checked=state.checked;el.setAttribute('aria-checked',state.aria);
                  window.modelChecked=state.aria==='true';}''',{'checked':checked,'aria':aria})
                await self.assert_blocked()
                events=await self.events()
                self.assertEqual(events['enter'],0)
                self.assertEqual(events['space'],0)
                self.assertEqual(events['toggles'],0)


if __name__=='__main__': unittest.main()
