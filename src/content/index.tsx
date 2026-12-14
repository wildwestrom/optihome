import { createRoot } from 'react-dom/client';
import { createBridgeClient } from '../shared/messaging/bridgeClient';
import type { ExtensionRequest, ExtensionResponse } from '../shared/messaging/protocol';
import { ChatBubble } from './components/ChatBubble';
import { createContentCoordinator } from './coordinator';
import { mountShadowHost } from './shadowHost';
import shadowStyles from './styles.css?inline';

function sendToBackground(message: ExtensionRequest): Promise<ExtensionResponse> {
  return chrome.runtime.sendMessage<ExtensionRequest, ExtensionResponse>(message);
}

function bootstrap(): void {
  const mounted = mountShadowHost(document, shadowStyles);
  const coordinator = createContentCoordinator({
    bridgeClient: createBridgeClient(window),
    sendToBackground,
  });

  const root = createRoot(mounted.container);
  root.render(
    <ChatBubble
      onCheckConnection={() => coordinator.checkConnection()}
      onOpenSettings={() => coordinator.openSettings()}
    />,
  );
}

if (document.body) {
  bootstrap();
} else {
  document.addEventListener('DOMContentLoaded', bootstrap, { once: true });
}
