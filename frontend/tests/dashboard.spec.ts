import { test, expect, Page } from '@playwright/test';

const SESSION_ID = 'c5027bac-f56b-4870-a2d8-98ed33675896';
const LATEST_PROMPT = 'no new messages are receive. check again';

async function selectSession(page: Page) {
  const sessionLocator = page.locator('.sessions-col .item').filter({ hasText: SESSION_ID }).first();
  const hasTarget = await sessionLocator.count();
  if (hasTarget > 0) {
    await sessionLocator.click();
    return;
  }
  const firstSession = page.locator('.sessions-col .item').first();
  await expect(firstSession).toBeVisible();
  await firstSession.click();
}

test.describe('Codex dashboard realtime chat', () => {
  test('displays the latest streamed user message for the active session', async ({ page }) => {
    await page.goto('/');
    await expect(page.locator('header strong')).toHaveText('Codex Session Dashboard');

    await selectSession(page);

    // Wait briefly for the SSE snapshot to populate the chat list
    await expect(page.locator('.chat-container .chat-message').first()).toBeVisible();

    const targetMessage = page.locator('.chat-message .message-content').filter({ hasText: LATEST_PROMPT }).first();
    await expect(targetMessage).toBeVisible();
  });
});
