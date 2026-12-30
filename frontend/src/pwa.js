/* Service worker registration for the CoreLedger PWA.
   Registered in all environments; the worker itself is careful not to
   interfere with the Vite dev server (see public/sw.js). */

export function registerServiceWorker() {
  if (typeof window === "undefined" || !("serviceWorker" in navigator)) return;

  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch((err) => {
      // Non-fatal: the app still works without offline support.
      console.warn("Service worker registration failed:", err);
    });
  });
}
