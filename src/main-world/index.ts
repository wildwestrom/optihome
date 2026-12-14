import { installMainWorldBridge } from './bridge';

declare global {
  interface Window {
    __OPTIHOME_MAIN_BRIDGE_INSTALLED__?: boolean;
  }
}

if (!window.__OPTIHOME_MAIN_BRIDGE_INSTALLED__) {
  window.__OPTIHOME_MAIN_BRIDGE_INSTALLED__ = true;
  installMainWorldBridge(window);
}
