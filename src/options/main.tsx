import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { getBuildDevSeedKeys } from '../shared/config/apiKeys';
import { OptionsApp } from './OptionsApp';
import './styles.css';

const rootEl = document.getElementById('root');
if (rootEl) {
  createRoot(rootEl).render(
    <StrictMode>
      <OptionsApp storage={chrome.storage.local} devSeedKeys={getBuildDevSeedKeys()} />
    </StrictMode>,
  );
}
