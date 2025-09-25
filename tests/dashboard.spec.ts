import { test, expect } from '@playwright/test';

const SESSION_ID = process.env.DASH_SESSION_ID ?? 'c5027bac-f56b-4870-a2d8-98ed33675896';
const LATEST_PROMPT = process.env.DASH_LATEST_PROMPT ?? 'no new messages are receive. check again';

async function openDashboard(page) {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  // allow SSE to hydrate
  await page.waitForTimeout(1500);
}

test.describe('Codex dashboard UI', () => {
  test('shows sessions and latest chat message', async ({ page }) => {
    await openDashboard(page);

    await expect(page.locator('header strong')).toHaveText('Codex Session Dashboard');

    const sessions = page.locator('.sessions-col .item');
    await expect(sessions.first()).toBeVisible();

    const target = sessions.filter({ hasText: SESSION_ID }).first();
    if (await target.count()) {
      await target.click();
    } else {
      await sessions.first().click();
    }

    const chatMessages = page.locator('.chat-container .chat-message');
    await expect(chatMessages.first()).toBeVisible();
    const latest = chatMessages.locator('.message-content').filter({ hasText: LATEST_PROMPT }).first();
    await expect(latest).toBeVisible();
  });

  test('marking a session read clears unread badge', async ({ page }) => {
    await openDashboard(page);

    const sessions = page.locator('.sessions-col .item');
    await expect(sessions.first()).toBeVisible();

    if (await sessions.count() < 2) {
      test.info().annotations.push({ type: 'info', description: 'Only one session available; skipping unread badge assertion.' });
      return;
    }

    const firstSession = sessions.first();
    const secondSession = sessions.nth(1);

    await firstSession.click();
    await page.waitForTimeout(300);
    await secondSession.click();
    await page.waitForTimeout(300);
    await firstSession.click();
    await page.waitForTimeout(300);

    const badgeText = await firstSession.locator('.muted strong').first().textContent().catch(() => '');
    if (badgeText) {
      expect(badgeText.trim()).toBe('(0)');
    }
  });
});
