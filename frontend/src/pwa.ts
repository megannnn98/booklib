interface InstallPromptEvent extends Event {
  prompt(): Promise<void>;
  userChoice: Promise<{ outcome: string }>;
}

/** Высота строки состояния Android в CSS px: точную браузер не сообщает. */
const STATUS_BAR_HEIGHT = '36px';

/**
 * Отступ под строку состояния, когда PWA занимает весь экран, а браузер отдаёт
 * safe-area-inset-top = 0 (Firefox на Android). Если окно ниже экрана, строка
 * состояния лежит вне страницы и отступ не нужен.
 */
function reserveStatusBar(): void {
  const coversScreen = window.innerHeight >= window.screen.height - 1;
  document.documentElement.style.setProperty('--status-bar', coversScreen ? STATUS_BAR_HEIGHT : '0px');
}

function bindStatusBar(): void {
  if (!/Android/.test(navigator.userAgent)) return;
  reserveStatusBar();
  let width = window.innerWidth;
  window.addEventListener('resize', () => {
    // Меняется только высота — это экранная клавиатура, а не поворот.
    if (window.innerWidth === width) return;
    width = window.innerWidth;
    reserveStatusBar();
  });
}

export function bindPwa(): void {
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('/sw.js').catch((error: unknown) => {
        console.warn('serviceWorker registration failed:', error);
      });
    });
  }
  const standalone = window.matchMedia('(display-mode: standalone)').matches ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true;
  if (standalone) {
    bindStatusBar();
    return;
  }
  const btn = document.getElementById('installBtn');
  if (!btn) return;
  let deferredPrompt: InstallPromptEvent | null = null;
  window.addEventListener('beforeinstallprompt', (event) => {
    event.preventDefault();
    // Chromium exposes this event outside lib.dom's standard WindowEventMap.
    deferredPrompt = event as InstallPromptEvent;
    btn.hidden = false;
  });
  btn.addEventListener('click', async () => {
    if (!deferredPrompt) return;
    void deferredPrompt.prompt();
    await deferredPrompt.userChoice;
    deferredPrompt = null;
    btn.hidden = true;
  });
  window.addEventListener('appinstalled', () => {
    btn.hidden = true;
    deferredPrompt = null;
  });
}
