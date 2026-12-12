"""Browser sessions for application automation (Playwright, Chromium, headless)."""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

from playwright.async_api import Page, async_playwright

from app.core.config import get_settings

BrowserFactory = Callable[[], AbstractAsyncContextManager[Page]]


@asynccontextmanager
async def chromium_page() -> AsyncIterator[Page]:
    settings = get_settings()
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=settings.browser_headless,
            executable_path=settings.browser_executable_path or None,
        )
        try:
            context = await browser.new_context(accept_downloads=False,
                                                user_agent=None, locale="en-US")
            page = await context.new_page()
            page.set_default_timeout(settings.browser_timeout_seconds * 1000)
            yield page
        finally:
            await browser.close()
