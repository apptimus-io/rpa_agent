from __future__ import annotations

from contextlib import asynccontextmanager

from .config import AgentConfig


@asynccontextmanager
async def chromium_page(config: AgentConfig):
    try:
        from playwright.async_api import async_playwright
    except ImportError as error:
        raise RuntimeError("Playwright is not installed. Run `pip install -r requirements.txt`.") from error

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=config.headless)
        context = await browser.new_context(accept_downloads=True)
        page = await context.new_page()
        try:
            yield page
        finally:
            await context.close()
            await browser.close()
