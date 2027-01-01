/* Service worker registration for the CoreLedger PWA.
   Registered in all environments; the worker itself is careful not to
   interfere with the Vite dev server (see public/sw.js). */

let deferredInstallPrompt = null;
const installPromptListeners = new Set();

const rememberInstallPrompt = (event) => {
  deferredInstallPrompt = event || null;
  if (typeof window !== "undefined") {
    window.__clInstallPrompt = deferredInstallPrompt;
  }
  installPromptListeners.forEach((listener) => listener(deferredInstallPrompt));
};

export function captureInstallPrompt() {
  if (typeof window === "undefined") return;

  if (window.__clInstallPrompt) {
    rememberInstallPrompt(window.__clInstallPrompt);
  }

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    rememberInstallPrompt(event);
  });

  window.addEventListener("cl-installprompt", () => {
    if (window.__clInstallPrompt) rememberInstallPrompt(window.__clInstallPrompt);
  });

  const onInstalled = () => {
    rememberInstallPrompt(null);
    try {
      localStorage.setItem("cl-app-installed", "1");
    } catch {
      /* ignore */
    }
  };

  window.addEventListener("appinstalled", onInstalled);
  window.addEventListener("cl-appinstalled", onInstalled);
}

export function getDeferredInstallPrompt() {
  return deferredInstallPrompt || (typeof window !== "undefined" ? window.__clInstallPrompt : null);
}

export function clearDeferredInstallPrompt() {
  deferredInstallPrompt = null;
  if (typeof window !== "undefined") window.__clInstallPrompt = null;
}

export function subscribeInstallPrompt(listener) {
  installPromptListeners.add(listener);
  return () => installPromptListeners.delete(listener);
}

export function registerServiceWorker() {
  if (typeof window === "undefined" || !("serviceWorker" in navigator)) return;

  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch((err) => {
      // Non-fatal: the app still works without offline support.
      console.warn("Service worker registration failed:", err);
    });
  });
}
