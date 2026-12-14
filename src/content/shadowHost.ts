export const SHADOW_HOST_ID = 'optihome-shadow-host';
const MOUNT_ROOT_ID = 'optihome-mount-root';
const STYLE_ELEMENT_ID = 'optihome-shadow-styles';

export interface MountedShadowHost {
  readonly host: HTMLElement;
  readonly shadowRoot: ShadowRoot;
  readonly container: HTMLElement;
  unmount(): void;
}

export function mountShadowHost(doc: Document, cssText: string): MountedShadowHost {
  let host = doc.getElementById(SHADOW_HOST_ID);
  if (!host) {
    host = doc.createElement('div');
    host.id = SHADOW_HOST_ID;
    host.style.position = 'fixed';
    host.style.right = '0';
    host.style.bottom = '0';
    host.style.zIndex = '2147483647';
    host.style.pointerEvents = 'none';
    doc.body.appendChild(host);
  }

  const shadowRoot = host.shadowRoot ?? host.attachShadow({ mode: 'open' });

  let styleEl = shadowRoot.getElementById(STYLE_ELEMENT_ID) as HTMLStyleElement | null;
  if (!styleEl) {
    styleEl = doc.createElement('style');
    styleEl.id = STYLE_ELEMENT_ID;
    shadowRoot.appendChild(styleEl);
  }
  styleEl.textContent = cssText;

  let container = shadowRoot.getElementById(MOUNT_ROOT_ID) as HTMLElement | null;
  if (!container) {
    container = doc.createElement('div');
    container.id = MOUNT_ROOT_ID;
    shadowRoot.appendChild(container);
  }

  return {
    host,
    shadowRoot,
    container,
    unmount() {
      host?.remove();
    },
  };
}
