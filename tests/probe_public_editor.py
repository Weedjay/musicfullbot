"""Public editor preparation only. Fresh native profile, never Create Song."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import threading
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from musicfull.embedded import EmbeddedMusicful
from musicfull.musicful import Musicful

def main():
    import webview
    from playwright.async_api import async_playwright
    result={'generation':False,'login':False,'fresh_profile':True}
    root=Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix='mf-editor-',ignore_cleanup_errors=True) as temporary:
        window=webview.create_window('MusicFull — editor diagnostic (no generation)',html='<h1>Public editor diagnostic</h1>',width=1200,height=850)
        manager=EmbeddedMusicful(window,Path(temporary))
        async def check():
            try:
                assert window.events.loaded.wait(20)
                prepared=manager.prepare().result(25)
                async with async_playwright() as pw:
                    browser=await pw.chromium.connect_over_cdp(prepared['endpoint'],no_defaults=True)
                    page=None
                    for context in browser.contexts:
                        for candidate in context.pages:
                            session=await context.new_cdp_session(candidate)
                            identifier=(await session.send('Target.getTargetInfo'))['targetInfo']['targetId']; await session.detach()
                            if identifier==prepared['target_id']:page=candidate
                    assert page
                    page.set_default_timeout(1800)
                    from musicfull.site_notices import install_notice_handler
                    await install_notice_handler(page)
                    await page.goto('https://www.musicful.ai/ai-music-generator/',wait_until='domcontentloaded',timeout=45000)
                    manager.show((30,60,1050,680)).result(5)
                    adapter=Musicful(page,threading.Event())
                    result['before']=await evidence(page)
                    try:
                        await adapter.apply_prompt('Gentle piano, warm strings, peaceful instrumental')
                        result['prepared']=True
                    except Exception as error:
                        result['prepared']=False; result['error']=str(error)
                    result['after']=await evidence(page)
                    result['promotion_closed']=await page.locator('.holiday-sale-banner:visible').count()==0
                    result['switch_html']=await page.locator('.instrumental-switch').evaluate_all('(nodes)=>nodes.map(n=>n.outerHTML.slice(0,12000))')
                    result['nearby_html']=await page.locator('.instrumental-switch').evaluate_all('(nodes)=>nodes.map(n=>n.parentElement.outerHTML.slice(0,20000))')
                    result['promotions']=await page.evaluate('''()=>[...document.querySelectorAll('[class*="close"],[class*="banner"],[class*="friday"]')].filter(n=>n.getClientRects().length&&getComputedStyle(n).visibility!=='hidden').slice(0,16).map(n=>({tag:n.tagName,cls:n.className,html:n.outerHTML.slice(0,2200)}))''')
                    result['layouts']=[]
                    for width,height in ((840,380),(840,300),(620,380),(1180,380),(620,240),(840,240)):
                        scale=manager._submit(lambda:float(window.native._scale)).result(5)
                        manager.show((30,60,1050,680)).result(5)
                        await page.wait_for_timeout(300)
                        for _ in range(2):
                            control=page.locator(adapter.config['instrumental'])
                            if not await control.is_checked() and await control.get_attribute('aria-checked')=='false':break
                            await page.locator(adapter.config['instrumental_toggle']).click()
                        assert not await page.locator(adapter.config['instrumental']).is_checked()
                        manager.show((5,50,round(width*scale),round(height*scale))).result(5)
                        await page.wait_for_timeout(300)
                        case={'requested':[width,height]}
                        try:
                            switch=page.locator(adapter.config['instrumental']);case['initial_checked']=await switch.is_checked()
                            await adapter.apply_prompt('Gentle piano, warm strings, peaceful instrumental')
                            case['prepared']=await switch.is_checked() and await switch.get_attribute('aria-checked')=='true'
                        except Exception as error:
                            case.update(prepared=False,error=str(error))
                        case['evidence']=await evidence(page)
                        if not case['prepared']:
                            toggle=page.locator(adapter.config['instrumental_toggle'])
                            case['ancestors']=await toggle.evaluate('''el=>{let out=[];for(let n=el;n;n=n.parentElement){const s=getComputedStyle(n);out.push({tag:n.tagName,cls:n.className,top:n.scrollTop,scroll:n.scrollHeight,client:n.clientHeight,overflow:s.overflowY})}return out}''')
                            await toggle.evaluate('el=>el.scrollIntoView({block:"center",inline:"nearest"})')
                            try:
                                await toggle.click(timeout=1800)
                                case['center_scroll_recovered']=await page.locator(adapter.config['instrumental']).is_checked()
                            except Exception as error:case['center_scroll_error']=str(error)
                            case['after_scroll']=await evidence(page)
                            if not await page.locator(adapter.config['instrumental']).is_checked():
                                try:
                                    await page.locator(adapter.config['instrumental']).press('Enter')
                                    await page.wait_for_timeout(250)
                                    case['keyboard_recovered']=await page.locator(adapter.config['instrumental']).is_checked()
                                    case['keyboard_aria']=await page.locator(adapter.config['instrumental']).get_attribute('aria-checked')
                                except Exception as error:case['keyboard_error']=str(error)
                        result['layouts'].append(case)
            except Exception as error:
                import traceback
                result.update(error=str(error),traceback=traceback.format_exc())
            finally:manager.dispose().result(10);window.destroy()
        webview.start(lambda:asyncio.run(check()),gui='edgechromium',private_mode=True,storage_path=str(Path(temporary)/'shell'))
    output=root/'.test-data/public-editor-after-fix.json';output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=True))

async def evidence(page):
    return await page.evaluate('''()=>{
      const t=document.querySelector('.instrumental-switch');const r=t?.getBoundingClientRect();
      const hit=r?document.elementFromPoint(r.x+r.width/2,r.y+r.height/2):null;
      const chain=[];let n=hit;for(let i=0;n&&i<6;i++,n=n.parentElement)chain.push({tag:n.tagName,cls:n.className,role:n.getAttribute('role'),text:(n.innerText||'').slice(0,220)});
      return {title:document.title,origin:location.origin,viewport:[innerWidth,innerHeight],
        simple:document.querySelector('button.functional-tabs__button[aria-pressed=true]')?.textContent,
        rect:r?{x:r.x,y:r.y,width:r.width,height:r.height}:null,hit:chain,
        dialogs:[...document.querySelectorAll('[role=dialog],.el-overlay,.el-popper')].filter(n=>n.getClientRects().length&&getComputedStyle(n).visibility==='visible').map(n=>({cls:n.className,text:(n.innerText||'').slice(0,600)}))};}''')

if __name__=='__main__':main()
