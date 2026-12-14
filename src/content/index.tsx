import { createRoot } from 'react-dom/client';
import { createBridgeClient } from '../shared/messaging/bridgeClient';
import type { ExtensionRequest, ExtensionResponse } from '../shared/messaging/protocol';
import { ChatBubble } from './components/ChatBubble';
import { createContentCoordinator } from './coordinator';
import { createNaverLandFilterController } from './naverLand/filterController';
import { createListingMonitor } from './naverLand/listingMonitor';
import { mountShadowHost } from './shadowHost';
import shadowStyles from './styles.css?inline';

function sendToBackground(message: ExtensionRequest): Promise<ExtensionResponse> {
  return chrome.runtime.sendMessage<ExtensionRequest, ExtensionResponse>(message);
}

function bootstrap(): void {
  const mounted = mountShadowHost(document, shadowStyles);
  const bridgeClient = createBridgeClient(window);
  const filterController = createNaverLandFilterController({
    getHref: () => window.location.href,
    doc: document,
    bridgeClient,
  });
  const listingMonitor = createListingMonitor({
    doc: document,
    classifyTraps: async (items) => {
      const response = await sendToBackground({
        type: 'CLASSIFY_LISTING_TRAPS',
        items,
      });
      if (!response.ok || response.type !== 'CLASSIFY_LISTING_TRAPS_RESULT') {
        throw new Error(response.ok ? '예상치 못한 분류기 응답입니다.' : response.error);
      }
      return response.outcomes;
    },
  });
  listingMonitor.start();

  bridgeClient.onListingBatch((records) => {
    listingMonitor.ingestRecords(records);
  });
  void bridgeClient.syncInterceptedListings().then((records) => {
    listingMonitor.ingestRecords(records);
  });

  const coordinator = createContentCoordinator({
    bridgeClient,
    sendToBackground,
    filterController,
    listingMonitor,
  });

  const root = createRoot(mounted.container);
  root.render(
    <ChatBubble
      onSendMessage={(params) => coordinator.runChatTurn(params)}
      onApplyCriteriaPatch={(patch, currentCriteria) =>
        coordinator.applyCriteriaChange(patch, currentCriteria)
      }
      onSyncCriteriaFromUrl={(existing) => coordinator.syncCriteriaFromUrl(existing)}
      onCheckConnection={() => coordinator.checkConnection()}
      onOpenSettings={() => coordinator.openSettings()}
      onPanelLeftEdgeChange={(panelLeftPx) => {
        void bridgeClient.setChatPanelLeftEdge(panelLeftPx);
      }}
    />,
  );
}

if (document.body) {
  bootstrap();
} else {
  document.addEventListener('DOMContentLoaded', bootstrap, { once: true });
}
