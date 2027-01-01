import { useEffect, useState } from "react";
import {
  clearDeferredInstallPrompt,
  getDeferredInstallPrompt,
  subscribeInstallPrompt,
} from "../pwa";

const DISMISS_KEY = "cl-install-banner-dismissed";

const isStandalone = () =>
  (typeof window !== "undefined" &&
    window.matchMedia?.("(display-mode: standalone)").matches) ||
  window.navigator.standalone === true;

const isIos = () =>
  /iphone|ipad|ipod/i.test(window.navigator.userAgent) && !window.MSStream;

const alreadyInstalled = () => {
  if (isStandalone()) return true;
  try {
    return localStorage.getItem("cl-app-installed") === "1";
  } catch {
    return false;
  }
};

const wasDismissed = () => {
  try {
    return localStorage.getItem(DISMISS_KEY) === "1";
  } catch {
    return false;
  }
};

const rememberDismissed = () => {
  try {
    localStorage.setItem(DISMISS_KEY, "1");
  } catch {
    /* ignore */
  }
};

const waitForInstallPrompt = (timeoutMs) =>
  new Promise((resolve) => {
    const existing = getDeferredInstallPrompt();
    if (existing) {
      resolve(existing);
      return;
    }

    const timer = window.setTimeout(() => {
      unsubscribe();
      resolve(getDeferredInstallPrompt());
    }, timeoutMs);

    const unsubscribe = subscribeInstallPrompt((event) => {
      if (!event) return;
      window.clearTimeout(timer);
      unsubscribe();
      resolve(event);
    });
  });

export default function InstallPrompt() {
  const [deferred, setDeferred] = useState(() => getDeferredInstallPrompt());
  const [visible, setVisible] = useState(false);
  const [iosHint, setIosHint] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [message, setMessage] = useState("");

  useEffect(() => {
    if (alreadyInstalled() || wasDismissed()) return undefined;

    setVisible(true);
    if (isIos()) setIosHint(true);

    const unsubscribe = subscribeInstallPrompt((event) => {
      setDeferred(event);
      if (!event) setVisible(false);
    });

    const onInstalled = () => {
      setVisible(false);
      setDeferred(null);
    };
    window.addEventListener("appinstalled", onInstalled);

    return () => {
      unsubscribe();
      window.removeEventListener("appinstalled", onInstalled);
    };
  }, []);

  const dismiss = () => {
    setVisible(false);
    rememberDismissed();
  };

  const install = async () => {
    if (iosHint) {
      setMessage("Tap Share, then Add to Home Screen.");
      return;
    }

    setInstalling(true);
    setMessage("");
    try {
      const promptEvent = deferred || getDeferredInstallPrompt() || (await waitForInstallPrompt(4000));
      if (!promptEvent) {
        setMessage("Open the browser menu and tap Install app.");
        return;
      }

      promptEvent.prompt();
      const choice = await promptEvent.userChoice;
      clearDeferredInstallPrompt();
      setDeferred(null);
      if (choice?.outcome === "accepted") {
        setVisible(false);
        rememberDismissed();
      }
    } finally {
      setInstalling(false);
    }
  };

  if (!visible) return null;

  return (
    <div className="fixed inset-x-0 bottom-0 z-50 px-3 pb-[env(safe-area-inset-bottom)]">
      <div className="mx-auto mb-3 flex max-w-md items-center gap-3 rounded-2xl border border-slate-200 bg-white/95 p-3 shadow-xl backdrop-blur dark:border-slate-700 dark:bg-slate-800/95">
        <img
          src="/pwa-192.png"
          alt=""
          className="h-10 w-10 shrink-0 rounded-xl"
        />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-slate-800 dark:text-slate-100">
            Install mobile app
          </p>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            {message ||
              (iosHint
                ? "Add CoreLedger to your home screen."
                : "Install CoreLedger on this device.")}
          </p>
        </div>
        <button
          type="button"
          onClick={install}
          disabled={installing}
          className="shrink-0 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-blue-700 disabled:opacity-60"
        >
          {installing ? "Installing" : "Install"}
        </button>
        <button
          type="button"
          onClick={dismiss}
          aria-label="Dismiss"
          className="shrink-0 rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-600 dark:hover:bg-slate-700 dark:hover:text-slate-200"
        >
          <svg
            viewBox="0 0 24 24"
            className="h-4 w-4"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
          >
            <path d="M18 6 6 18M6 6l12 12" />
          </svg>
        </button>
      </div>
    </div>
  );
}
