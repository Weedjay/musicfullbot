"""Inspect only editor controls in the app's own Brave profile; never submit songs."""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from playwright.async_api import async_playwright
from musicfull.browser import connect


async def main():
    async with async_playwright() as playwright:
        context, page = await connect(playwright, '')
        try:
            await page.wait_for_timeout(4000)
            print('URL:', page.url)
            print('Editor:', await page.get_by_text('Song Description', exact=True).count())
            simple = page.get_by_text('Simple', exact=True)
            if await simple.count() == 1 and await simple.is_visible():
                await simple.click()
                await page.wait_for_timeout(1200)
            controls = await page.locator('textarea, [role="switch"], input[type="checkbox"]').evaluate_all(
                '(nodes) => nodes.map(n => n.outerHTML)')
            print('EDITOR_CONTROLS:', json.dumps(controls, ensure_ascii=False))
            labels = await page.get_by_text('Instrumental', exact=True).evaluate_all(
                '(nodes) => nodes.map(n => n.parentElement.outerHTML)')
            print('INSTRUMENTAL:', json.dumps(labels, ensure_ascii=False))
            tabs = await page.get_by_text('Simple', exact=True).evaluate_all(
                '(nodes) => nodes.map(n => n.outerHTML)')
            print('SIMPLE:', json.dumps(tabs, ensure_ascii=False))
            print('DESCRIPTION_CONTAINER:', await page.locator('textarea').first.evaluate('(n) => n.parentElement.parentElement.outerHTML'))
            print('CREATE:', await page.get_by_role('button', name='Create Song', exact=True).evaluate_all('(ns) => ns.map(n => n.outerHTML)'))
            print('CARDS:', await page.locator('.song-card').count())
            print('LOGIN:', await page.get_by_text('Log in', exact=True).count())
            switch = page.locator('.instrumental-switch')
            if await switch.count() == 1:
                if not await switch.locator('input[role="switch"]').is_checked():
                    await switch.click()
                await page.wait_for_timeout(500)
                print('ENABLED:', await switch.evaluate('(n) => n.outerHTML'))
        finally:
            await context.close()


if __name__ == '__main__':
    asyncio.run(main())
