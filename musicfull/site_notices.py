"""Dismiss only the specific optional Musicful sale banner requested by users."""

PROMOTION_DISMISS_SCRIPT = r'''(() => {
  if (location.protocol !== 'https:' || !['www.musicful.ai','musicful.ai'].includes(location.hostname) || self !== top) return;
  if (window.__musicfullSaleNotice) return;
  Object.defineProperty(window,'__musicfullSaleNotice',{value:true});
  let scheduled=false, previous=null, attempts=0;
  const visible=el=>{const r=el.getBoundingClientRect(),s=getComputedStyle(el);return r.width>0&&r.height>0&&s.visibility!=='hidden'&&s.display!=='none'};
  const dismiss=()=>{
    scheduled=false;
    const banners=document.querySelectorAll('.holiday-sale-banner[role="region"][aria-label="Black Friday Deal"]');
    if(banners.length!==1 || !visible(banners[0])) return;
    const buttons=banners[0].querySelectorAll('button.holiday-sale-banner__dismiss[type="button"][aria-label="Close"]');
    if(buttons.length!==1 || buttons[0].disabled || !visible(buttons[0])) return;
    const button=buttons[0];
    if(previous!==button){previous=button;attempts=0;}
    if(attempts>=3) return;
    attempts++;
    button.click();
    // A server-rendered button may precede Vue hydration. Retry only this
    // same optional dismiss button, never Get the Deal or a generic X.
    if(button.isConnected && visible(button)) setTimeout(schedule,400);
  };
  const schedule=()=>{if(!scheduled){scheduled=true;setTimeout(dismiss,80);}};
  const start=()=>{new MutationObserver(schedule).observe(document.documentElement,{childList:true,subtree:true});schedule();};
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
})();'''


async def install_notice_handler(page):
    await page.add_init_script(PROMOTION_DISMISS_SCRIPT)
