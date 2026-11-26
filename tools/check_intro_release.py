"""Check the actual startup overlay and release of the real frontend."""
import json
from pathlib import Path
import sys
import time
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

def main():
    from playwright.sync_api import sync_playwright
    from musicfull.browser import find_browser
    ready=json.loads((ROOT/'.test-data/intro-preview-ready.json').read_text(encoding='utf-8'))
    output=ROOT/'.test-data/intro-release'; output.mkdir(parents=True,exist_ok=True)
    results=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=find_browser('brave'),headless=True)
        try:
            for theme,motion,width,height,failure in (
                ('light','no-preference',1366,768,None),
                ('dark','no-preference',1366,768,None),
                ('light','no-preference',640,360,None),
                ('dark','no-preference',390,844,None),
                ('light','reduce',1366,768,None),
                ('dark','reduce',640,360,None),
                ('light','no-preference',1366,768,'api'),
                ('dark','no-preference',640,360,'logo')):
                label=f'{theme}-{motion}-{width}-{failure or "ok"}'
                context=browser.new_context(viewport={'width':width,'height':height},
                    reduced_motion=motion,device_scale_factor=1.25)
                page=context.new_page(); errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                def state(route):
                    if failure=='api': route.abort(); return
                    response=route.fetch(); body=response.json(); body['settings']['theme']=theme
                    route.fulfill(response=response,json=body)
                page.route('**/api/state',state)
                if failure=='logo': page.route('**/vendor/musicfull-logo.svg',lambda route:route.abort())
                started=time.perf_counter(); page.goto(ready['url'])
                if motion=='no-preference' and not failure:
                    page.wait_for_function('document.getElementById("startup-logo").complete')
                    page.wait_for_timeout(650)
                    measured=page.evaluate('''()=>{
                      const logo=document.querySelector('.startup-logo-frame').getBoundingClientRect();
                      const intro=document.getElementById('startup-intro').getBoundingClientRect();
                      const caption=document.querySelector('.startup-caption').getBoundingClientRect();
                      return {centerError:Math.max(Math.abs(logo.x+logo.width/2-intro.x-intro.width/2),Math.abs(logo.y+logo.height/2-intro.y-intro.height/2)),
                        captionBottom:caption.bottom,height:innerHeight,inert:document.querySelector('.app-shell').inert,
                        logoWidth:document.getElementById('startup-logo').naturalWidth,
                        background:getComputedStyle(document.getElementById('startup-intro')).backgroundColor};}''')
                    assert measured['centerError']<1 and measured['inert']
                    assert measured['captionBottom']<=height+1, measured
                    assert measured['logoWidth']>=1024
                    assert measured['background']=='rgb(5, 10, 7)', measured
                    page.wait_for_selector('#startup-intro.is-exiting',state='attached')
                    page.wait_for_timeout(450)
                    transition=page.evaluate('''()=>({transform:getComputedStyle(document.querySelector('.startup-logo-frame')).transform,inert:document.querySelector('.app-shell').inert})''')
                    assert transition['transform']!='none' and transition['inert']
                page.wait_for_selector('#startup-intro',state='hidden',timeout=10000)
                elapsed=time.perf_counter()-started
                assert page.evaluate('!document.querySelector(".app-shell").inert && !document.documentElement.classList.contains("intro-active")')
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                assert not errors, errors
                if failure=='api':
                    assert page.locator('#connection-notice').is_visible()
                    assert elapsed<3
                elif motion=='no-preference': assert elapsed>=3
                results.append({'case':label,'seconds':round(elapsed,3),'success':True})
                context.close()
        finally: browser.close()
    (output/'report.json').write_text(json.dumps({'success':True,'live_musicful':False,'checks':results},indent=2),encoding='utf-8')
    print(json.dumps(results))

if __name__=='__main__':main()
