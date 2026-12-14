import { getBuildDevSeedKeys } from '../shared/config/apiKeys';
import { getBuildProxyUrl } from '../shared/config/proxy';
import { createBackgroundRouter } from './router';

const router = createBackgroundRouter({
  storage: chrome.storage.local,
  devSeedKeys: getBuildDevSeedKeys(),
  proxyBaseUrl: getBuildProxyUrl(),
  openOptionsPage: () => chrome.runtime.openOptionsPage(),
});

chrome.runtime.onInstalled.addListener(() => {
  void router.initialize();
});

chrome.runtime.onStartup.addListener(() => {
  void router.initialize();
});

// Seed immediately when the service worker wakes up in dev builds (idempotent).
void router.initialize();

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  void router
    .handleMessage(message)
    .then((response) => sendResponse(response))
    .catch((err: unknown) => {
      const error = err instanceof Error ? err.message : String(err);
      sendResponse({ ok: false, error });
    });
  return true;
});
