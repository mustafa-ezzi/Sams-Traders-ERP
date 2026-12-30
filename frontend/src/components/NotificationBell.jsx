import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import notificationService from "../api/services/notificationService";

const POLL_MS = 20000;

const formatWhen = (value) => {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString();
};

const NotificationBell = () => {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [loading, setLoading] = useState(false);
  const latestIdRef = useRef("");
  const panelRef = useRef(null);

  const refreshCount = async () => {
    try {
      const result = await notificationService.unreadCount();
      setUnreadCount(result.unreadCount);
      if (
        result.latestId &&
        latestIdRef.current &&
        result.latestId !== latestIdRef.current &&
        result.unreadCount > 0 &&
        typeof Notification !== "undefined" &&
        Notification.permission === "granted"
      ) {
        try {
          new Notification("CoreLedger", {
            body: "You have a new sales order notification.",
            icon: "/pwa-192.png",
          });
        } catch {
          /* ignore unsupported notification constructors */
        }
      }
      if (result.latestId) latestIdRef.current = result.latestId;
    } catch {
      /* keep last known count */
    }
  };

  const loadList = async () => {
    setLoading(true);
    try {
      const result = await notificationService.list({ limit: 30 });
      setItems(result.data);
      setUnreadCount(result.unreadCount);
    } catch {
      setItems([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    refreshCount();
    const timer = window.setInterval(refreshCount, POLL_MS);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!open) return undefined;
    loadList();
    const onPointer = (event) => {
      if (panelRef.current && !panelRef.current.contains(event.target)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointer);
    return () => document.removeEventListener("mousedown", onPointer);
  }, [open]);

  const enableBrowserAlerts = async () => {
    if (typeof Notification === "undefined") return;
    if (Notification.permission === "default") {
      try {
        await Notification.requestPermission();
      } catch {
        /* ignore */
      }
    }
  };

  const handleOpen = async () => {
    const next = !open;
    setOpen(next);
    if (next) await enableBrowserAlerts();
  };

  const handleItemClick = async (item) => {
    try {
      if (!item.is_read) {
        const result = await notificationService.markRead(item.id);
        setUnreadCount(result.unreadCount);
        setItems((current) =>
          current.map((row) =>
            row.id === item.id ? { ...row, is_read: true } : row,
          ),
        );
      }
    } catch {
      /* still navigate */
    }
    setOpen(false);
    if (item.link_path) navigate(item.link_path);
  };

  const handleMarkAll = async () => {
    try {
      await notificationService.markAllRead();
      setUnreadCount(0);
      setItems((current) => current.map((row) => ({ ...row, is_read: true })));
    } catch {
      /* ignore */
    }
  };

  return (
    <div className="relative" ref={panelRef}>
      <button
        type="button"
        onClick={handleOpen}
        aria-label="Notifications"
        title="Notifications"
        className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-600 shadow-sm transition hover:bg-slate-50 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
      >
        <svg
          viewBox="0 0 24 24"
          className="h-4 w-4"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9" />
          <path d="M13.73 21a2 2 0 0 1-3.46 0" />
        </svg>
        {unreadCount > 0 ? (
          <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-rose-500 px-1 text-[9px] font-bold text-white">
            {unreadCount > 9 ? "9+" : unreadCount}
          </span>
        ) : null}
      </button>

      {open ? (
        <div className="fixed inset-x-3 top-14 z-40 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl dark:border-slate-700 dark:bg-slate-800 sm:absolute sm:inset-x-auto sm:right-0 sm:top-auto sm:mt-2 sm:w-[22rem]">
          <div className="flex items-center justify-between border-b border-slate-100 px-3 py-2 dark:border-slate-700">
            <p className="text-sm font-semibold text-slate-800 dark:text-slate-100">
              Notifications
            </p>
            {unreadCount > 0 ? (
              <button
                type="button"
                onClick={handleMarkAll}
                className="text-xs font-semibold text-blue-600 hover:underline dark:text-blue-400"
              >
                Mark all read
              </button>
            ) : null}
          </div>
          <div className="max-h-80 overflow-y-auto">
            {loading ? (
              <p className="px-3 py-6 text-center text-sm text-slate-500">
                Loading…
              </p>
            ) : items.length === 0 ? (
              <p className="px-3 py-6 text-center text-sm text-slate-500">
                No notifications yet.
              </p>
            ) : (
              items.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => handleItemClick(item)}
                  className={`block w-full border-b border-slate-100 px-3 py-2.5 text-left last:border-b-0 dark:border-slate-700 ${
                    item.is_read
                      ? "bg-white dark:bg-slate-800"
                      : "bg-blue-50/80 dark:bg-blue-950/30"
                  }`}
                >
                  <p className="text-sm font-semibold text-slate-800 dark:text-slate-100">
                    {item.title}
                  </p>
                  <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                    {item.body}
                  </p>
                  <p className="mt-1 text-[10px] uppercase tracking-wide text-slate-400">
                    {formatWhen(item.created_at)}
                  </p>
                </button>
              ))
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
};

export default NotificationBell;
