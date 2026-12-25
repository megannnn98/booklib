import { afterEach, describe, expect, it, vi } from 'vitest';
import { bindPwa } from '../src/pwa';
import { mountPage } from './helpers/page';

it('offers installation only after a deferred browser prompt and hides it after installation', () => {
  const doc = mountPage();
  bindPwa();
  const prompt = new Event('beforeinstallprompt', { cancelable: true });
  window.dispatchEvent(prompt);
  expect(prompt.defaultPrevented).toBe(true);
  expect(doc.getElementById('installBtn')?.hidden).toBe(false);
  window.dispatchEvent(new Event('appinstalled'));
  expect(doc.getElementById('installBtn')?.hidden).toBe(true);
});

describe('status bar inset in an installed app', () => {
  const inset = () => document.documentElement.style.getPropertyValue('--status-bar');

  function open(options: { android: boolean; standalone: boolean; height: number }): void {
    vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(options.android ? 'Android 15; Mobile' : 'X11; Linux');
    vi.spyOn(window, 'matchMedia').mockImplementation((query) => (
      { matches: options.standalone && query === '(display-mode: standalone)' } as MediaQueryList));
    vi.stubGlobal('screen', { height: 800 });
    vi.stubGlobal('innerWidth', 360);
    vi.stubGlobal('innerHeight', options.height);
    mountPage();
    bindPwa();
  }

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.documentElement.style.removeProperty('--status-bar');
  });

  it('is reserved when the page covers the whole screen', () => {
    open({ android: true, standalone: true, height: 800 });
    expect(inset()).toBe('36px');
  });

  it('is not reserved when the system bar is outside the page', () => {
    open({ android: true, standalone: true, height: 764 });
    expect(inset()).toBe('0px');
  });

  it.each([
    { android: true, standalone: false, height: 800 },
    { android: false, standalone: true, height: 800 },
  ])('is left alone outside an installed Android app: %o', (options) => {
    open(options);
    expect(inset()).toBe('');
  });

  it('survives the on-screen keyboard and is recomputed after rotation', () => {
    open({ android: true, standalone: true, height: 800 });
    vi.stubGlobal('innerHeight', 450);
    window.dispatchEvent(new Event('resize'));
    expect(inset()).toBe('36px');
    vi.stubGlobal('innerWidth', 764);
    vi.stubGlobal('screen', { height: 480 });
    window.dispatchEvent(new Event('resize'));
    expect(inset()).toBe('0px');
  });
});
