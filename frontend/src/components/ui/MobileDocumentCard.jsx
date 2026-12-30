import { useState } from "react";

const MobileDocumentCard = ({
  title,
  number,
  date,
  address,
  statusLabel,
  statusClassName = "",
  amounts = [],
  actions = null,
  highlightClassName = "",
}) => {
  const [open, setOpen] = useState(false);

  return (
    <article
      className={`overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm dark:border-slate-700 dark:bg-slate-800 ${highlightClassName}`}
    >
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="flex w-full items-start gap-3 px-3.5 py-3 text-left"
        aria-expanded={open}
      >
        <div className="min-w-0 flex-1">
          <div className="flex items-start justify-between gap-2">
            <h3 className="truncate text-[15px] font-bold text-slate-900 dark:text-slate-100">
              {title || "—"}
            </h3>
            {statusLabel ? (
              <span
                className={`shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${statusClassName}`}
              >
                {statusLabel}
              </span>
            ) : null}
          </div>
          <div className="mt-1 flex items-center justify-between gap-3 text-xs text-slate-500 dark:text-slate-400">
            <span className="font-semibold text-slate-700 dark:text-slate-200">
              {number || "—"}
            </span>
            <span>{date || "—"}</span>
          </div>
        </div>
        <span
          className={`mt-1 shrink-0 text-slate-400 transition-transform ${
            open ? "rotate-180" : ""
          }`}
          aria-hidden
        >
          <svg
            viewBox="0 0 24 24"
            className="h-4 w-4"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="m6 9 6 6 6-6" />
          </svg>
        </span>
      </button>

      {open ? (
        <div className="border-t border-slate-100 px-3.5 pb-3.5 pt-2 dark:border-slate-700">
          {actions ? (
            <div className="mb-3 flex flex-wrap items-center gap-1.5">{actions}</div>
          ) : null}
          <p className="text-sm leading-5 text-slate-600 dark:text-slate-300">
            {(address || "").trim() || "No address"}
          </p>
          {amounts.length ? (
            <div className="mt-3 grid grid-cols-2 gap-2">
              {amounts.map((item) => (
                <div
                  key={item.label}
                  className="rounded-xl bg-slate-50 px-3 py-2 dark:bg-slate-900/50"
                >
                  <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-slate-400">
                    {item.label}
                  </p>
                  <p
                    className={`mt-0.5 text-sm font-semibold ${
                      item.className || "text-slate-800 dark:text-slate-100"
                    }`}
                  >
                    {item.value}
                  </p>
                </div>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}
    </article>
  );
};

export default MobileDocumentCard;
