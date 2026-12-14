import { afterEach, describe, expect, it } from 'vitest';
import { SHADOW_HOST_ID, mountShadowHost } from './shadowHost';

describe('mountShadowHost', () => {
  afterEach(() => {
    document.getElementById(SHADOW_HOST_ID)?.remove();
  });

  it('mounts a Shadow DOM host with isolated styles and mount container', () => {
    const mounted = mountShadowHost(document, '.optihome-root { color: red; }');

    const host = document.getElementById(SHADOW_HOST_ID);
    expect(host).not.toBeNull();
    expect(host?.shadowRoot).not.toBeNull();

    const styleEl = host?.shadowRoot?.querySelector('style');
    expect(styleEl?.textContent).toContain('.optihome-root { color: red; }');
    expect(mounted.container.parentNode).toBe(host?.shadowRoot);

    mounted.unmount();
    expect(document.getElementById(SHADOW_HOST_ID)).toBeNull();
  });

  it('reuses the existing host idempotently if called twice', () => {
    const first = mountShadowHost(document, '.a {}');
    const second = mountShadowHost(document, '.b {}');

    expect(document.querySelectorAll(`#${SHADOW_HOST_ID}`)).toHaveLength(1);
    expect(second.host).toBe(first.host);

    second.unmount();
  });
});
