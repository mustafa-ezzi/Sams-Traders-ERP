import { Link } from "react-router-dom";
import {
  count,
  formatDay,
  humanize,
  money,
  moneyShort,
  percentOf,
} from "../../utils/dashboardData";
import { DashIcon, IconWell } from "./DashboardIcons";

const activityIcon = (documentType) => {
  const type = String(documentType || "").toUpperCase();
  if (type.includes("SALES_INVOICE") || type.includes("SALES_ORDER")) return "invoice";
  if (type.includes("RECEIPT")) return "receipt";
  if (type.includes("PURCHASE_INVOICE") || type.includes("PURCHASE_RETURN")) return "purchases";
  if (type.includes("PAYMENT") || type.includes("BANK")) return "payment";
  if (type.includes("EXPENSE")) return "expense";
  if (type.includes("SALES_RETURN")) return "sales";
  return "journal";
};

const activityAccent = (documentType) => {
  const type = String(documentType || "").toUpperCase();
  if (type.startsWith("SALES") || type.includes("RECEIPT")) return "var(--dash-in)";
  if (type.startsWith("PURCHASE") || type.includes("PAYMENT")) return "var(--dash-out)";
  if (type.includes("EXPENSE")) return "var(--dash-loss)";
  return "var(--dash-stock)";
};

/* ─── shared pieces ─────────────────────────────────────────── */
export const Panel = ({ title, note, icon, accent, children, className = "" }) => (
  <section className={`dash-card flex min-w-0 flex-col p-5 sm:p-6 ${className}`}>
    <header className="mb-5 flex items-start gap-3">
      {icon ? <IconWell name={icon} accent={accent} /> : null}
      <div className="min-w-0">
        <h2 className="text-base font-bold text-slate-900 dark:text-white">{title}</h2>
        {note ? (
          <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">{note}</p>
        ) : null}
      </div>
    </header>
    {children}
  </section>
);

const Swatch = ({ color }) => (
  <span
    aria-hidden="true"
    className="h-2.5 w-2.5 shrink-0 rounded-full"
    style={{ background: color }}
  />
);

/** Label + amount with a colour key, so figures double as the chart legend. */
export const Figure = ({ label, value, color, className = "", tone = "default" }) => (
  <div className={`min-w-0 ${className}`}>
    <dt
      className={`flex items-center gap-2 text-sm ${
        tone === "hero" ? "text-slate-300" : "text-slate-500 dark:text-slate-400"
      }`}
    >
      {color ? <Swatch color={color} /> : null}
      {label}
    </dt>
    <dd
      className={`mt-1 text-lg font-bold tabular-nums [overflow-wrap:anywhere] ${
        tone === "hero" ? "text-white" : "text-slate-900 dark:text-white"
      }`}
    >
      {value}
    </dd>
  </div>
);

const Empty = ({ children }) => <p className="dash-empty">{children}</p>;

/** Two amounts shown as shares of their sum. */
const SplitBar = ({ first, second, firstColor, secondColor }) => {
  const a = Math.max(0, Number(first || 0));
  const b = Math.max(0, Number(second || 0));
  return (
    <div
      aria-hidden="true"
      className="flex h-2.5 gap-1 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800"
    >
      {a > 0 ? (
        <span
          className="rounded-full"
          style={{ width: `${percentOf(a, a + b)}%`, background: firstColor }}
        />
      ) : null}
      {b > 0 ? (
        <span className="flex-1 rounded-full" style={{ background: secondColor }} />
      ) : null}
    </div>
  );
};

const Headline = ({ children, caption }) => (
  <div className="mb-5">
    <p className="text-[1.7rem] font-extrabold tracking-tight tabular-nums text-slate-900 [overflow-wrap:anywhere] dark:text-white">
      {children}
    </p>
    <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">{caption}</p>
  </div>
);

const MiniStat = ({ label, value, color }) => (
  <div className="rounded-2xl bg-slate-50/90 px-3.5 py-3 dark:bg-slate-950/40">
    <p className="flex items-center gap-2 text-xs font-semibold text-slate-500 dark:text-slate-400">
      {color ? <Swatch color={color} /> : null}
      {label}
    </p>
    <p className="mt-1 text-sm font-bold tabular-nums text-slate-900 [overflow-wrap:anywhere] dark:text-white">
      {value}
    </p>
  </div>
);

const Donut = ({ first, second, firstColor, secondColor }) => {
  const a = Math.max(0, Number(first || 0));
  const b = Math.max(0, Number(second || 0));
  const total = a + b;
  const radius = 34;
  const circumference = 2 * Math.PI * radius;
  const firstShare = total ? (a / total) * circumference : 0;
  return (
    <svg viewBox="0 0 88 88" className="h-[88px] w-[88px] shrink-0" aria-hidden="true">
      <circle
        cx="44"
        cy="44"
        r={radius}
        fill="none"
        stroke="currentColor"
        className="text-slate-100 dark:text-slate-800"
        strokeWidth="10"
      />
      {total ? (
        <>
          <circle
            cx="44"
            cy="44"
            r={radius}
            fill="none"
            stroke={firstColor}
            strokeWidth="10"
            strokeLinecap="round"
            strokeDasharray={`${firstShare} ${circumference}`}
            transform="rotate(-90 44 44)"
          />
          <circle
            cx="44"
            cy="44"
            r={radius}
            fill="none"
            stroke={secondColor}
            strokeWidth="10"
            strokeLinecap="round"
            strokeDasharray={`${circumference - firstShare} ${circumference}`}
            strokeDashoffset={-firstShare}
            transform="rotate(-90 44 44)"
          />
        </>
      ) : null}
    </svg>
  );
};

/* ─── position panels ───────────────────────────────────────── */
export const OutstandingPanel = ({ receivables, payables, note }) => {
  const net = Number(receivables || 0) - Number(payables || 0);
  return (
    <Panel
      title="Outstanding"
      note={note}
      icon="outstanding"
      accent="var(--dash-in)"
    >
      <Headline
        caption={net >= 0 ? "more owed to you than you owe" : "more owed by you than to you"}
      >
        {money(Math.abs(net))}
      </Headline>
      <SplitBar
        first={receivables}
        second={payables}
        firstColor="var(--dash-in)"
        secondColor="var(--dash-out)"
      />
      <div className="mt-4 grid grid-cols-2 gap-3">
        <MiniStat label="Receivables" value={money(receivables)} color="var(--dash-in)" />
        <MiniStat label="Payables" value={money(payables)} color="var(--dash-out)" />
      </div>
    </Panel>
  );
};

export const StockPanel = ({ stock }) => (
  <Panel title="Stock on hand" note="Current value" icon="stock" accent="var(--dash-stock)">
    <div className="mb-5 flex items-center gap-4">
      <Donut
        first={stock?.products}
        second={stock?.raw_materials}
        firstColor="var(--dash-stock)"
        secondColor="var(--dash-stock-soft)"
      />
      <div>
        <p className="text-[1.7rem] font-extrabold tracking-tight tabular-nums text-slate-900 [overflow-wrap:anywhere] dark:text-white">
          {money(stock?.total)}
        </p>
        <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">total stock value</p>
      </div>
    </div>
    <div className="mt-auto grid grid-cols-2 gap-3">
      <MiniStat
        label="Finished goods"
        value={money(stock?.products)}
        color="var(--dash-stock)"
      />
      <MiniStat
        label="Raw materials"
        value={money(stock?.raw_materials)}
        color="var(--dash-stock-soft)"
      />
    </div>
  </Panel>
);

export const JournalPanel = ({ journal, note }) => {
  const gap = Number(journal?.debit_total || 0) - Number(journal?.credit_total || 0);
  const balanced = Math.abs(gap) < 0.01;
  return (
    <Panel title="Journal" note={note} icon="journal" accent="var(--dash-gain)">
      <div className="mb-5 flex items-start gap-3">
        <span
          className={`mt-0.5 ${
            balanced
              ? "text-emerald-600 dark:text-emerald-400"
              : "text-rose-600 dark:text-rose-400"
          }`}
        >
          <DashIcon name={balanced ? "check" : "alert"} className="h-7 w-7" />
        </span>
        <div>
          <p
            className={`text-[1.7rem] font-extrabold tracking-tight tabular-nums ${
              balanced
                ? "text-emerald-700 dark:text-emerald-400"
                : "text-rose-700 dark:text-rose-400"
            }`}
          >
            {balanced ? "Balanced" : `Out by ${money(Math.abs(gap))}`}
          </p>
          <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">
            {count(journal?.lines_posted)} lines posted
          </p>
        </div>
      </div>
      <div className="mt-auto grid grid-cols-2 gap-3">
        <MiniStat label="Total debit" value={money(journal?.debit_total)} />
        <MiniStat label="Total credit" value={money(journal?.credit_total)} />
      </div>
    </Panel>
  );
};

/* ─── rankings ──────────────────────────────────────────────── */
export const RankingPanel = ({ title, note, items, color, emptyText, icon }) => {
  const largest = Math.max(1, ...items.map((item) => Number(item.amount || 0)));
  return (
    <Panel title={title} note={note} icon={icon} accent={color}>
      {items.length ? (
        <ol className="space-y-3.5">
          {items.map((item, index) => (
            <li key={item.name} className="flex items-center gap-3">
              <span
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-xs font-extrabold text-white"
                style={{ background: color }}
              >
                {index + 1}
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline justify-between gap-3 text-sm">
                  <span
                    className="truncate font-semibold text-slate-800 dark:text-slate-100"
                    title={item.name}
                  >
                    {item.name}
                  </span>
                  <span
                    className="shrink-0 font-semibold tabular-nums text-slate-600 dark:text-slate-300"
                    title={money(item.amount)}
                  >
                    {moneyShort(item.amount)}
                  </span>
                </div>
                <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                  <div
                    className="h-full rounded-full"
                    style={{
                      width: `${Math.max(4, percentOf(item.amount, largest))}%`,
                      background: color,
                    }}
                  />
                </div>
              </div>
            </li>
          ))}
        </ol>
      ) : (
        <Empty>{emptyText}</Empty>
      )}
    </Panel>
  );
};

/* ─── recent journal entries ────────────────────────────────── */
export const ActivityPanel = ({ items, note, className }) => (
  <Panel
    title="Latest journal entries"
    note={note}
    icon="activity"
    accent="var(--dash-in)"
    className={className}
  >
    {items.length ? (
      <ul className="space-y-1">
        {items.map((item) => {
          const unequal =
            Math.abs(Number(item.debit || 0) - Number(item.credit || 0)) >= 0.01;
          const accent = activityAccent(item.document_type);
          return (
            <li
              key={item.id}
              className="flex items-start gap-3 rounded-2xl px-2 py-2.5 transition-colors hover:bg-slate-50/90 dark:hover:bg-slate-800/60"
            >
              <IconWell name={activityIcon(item.document_type)} accent={accent} />
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-semibold text-slate-900 dark:text-white">
                  {item.people_name || humanize(item.document_type) || "Accounting entry"}
                </p>
                <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">
                  {[
                    item.people_name ? humanize(item.document_type) : "",
                    item.reference,
                  ]
                    .filter(Boolean)
                    .join(", ")}
                </p>
                {item.description ? (
                  <p
                    className="truncate text-sm text-slate-500 dark:text-slate-400"
                    title={item.description}
                  >
                    {item.description}
                  </p>
                ) : null}
              </div>
              <div className="shrink-0 text-right">
                {unequal ? (
                  <p className="text-sm font-bold tabular-nums text-rose-700 dark:text-rose-400">
                    Dr {money(item.debit)}
                    <br />
                    Cr {money(item.credit)}
                  </p>
                ) : (
                  <p className="text-sm font-bold tabular-nums text-slate-900 dark:text-white">
                    {money(item.debit)}
                  </p>
                )}
                <p className="mt-0.5 text-sm tabular-nums text-slate-500 dark:text-slate-400">
                  {formatDay(item.date)}
                </p>
              </div>
            </li>
          );
        })}
      </ul>
    ) : (
      <Empty>No journal entries in this period.</Empty>
    )}
  </Panel>
);

/* ─── record counts, linked to their list pages ─────────────── */
const RECORDS = [
  ["Products", "products", "/products", "products", "var(--dash-in)"],
  ["Raw materials", "raw_materials", "/raw-materials", "raw", "var(--dash-stock)"],
  ["Customers", "customers", "/customers", "customers", "var(--dash-in)"],
  ["Suppliers", "suppliers", "/suppliers", "suppliers", "var(--dash-out)"],
  ["Warehouses", "warehouses", "/warehouses", "warehouse", "var(--dash-stock)"],
  ["Opening stock", "opening_stock", "/opening-stock", "opening", "var(--dash-gain)"],
];

export const RecordsPanel = ({ counts, note, canOpen }) => (
  <Panel title="Records" note={note} icon="products" accent="var(--dash-in)">
    <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
      {RECORDS.map(([label, key, path, icon, accent]) => {
        const content = (
          <>
            <IconWell name={icon} accent={accent} className="h-9 w-9 rounded-[0.9rem]" />
            <span>
              <span className="block text-2xl font-extrabold tabular-nums text-slate-900 dark:text-white">
                {count(counts?.[key])}
              </span>
              <span className="text-sm text-slate-500 dark:text-slate-400">{label}</span>
            </span>
          </>
        );
        return (
          <li key={key}>
            {canOpen(path) ? (
              <Link
                to={path}
                className="dash-record focus-visible:outline-2 focus-visible:outline-blue-500"
              >
                {content}
              </Link>
            ) : (
              <div className="dash-record">{content}</div>
            )}
          </li>
        );
      })}
    </ul>
  </Panel>
);

/* ─── first-load placeholder ────────────────────────────────── */
export const DashboardSkeleton = () => (
  <div role="status" className="space-y-5">
    <span className="sr-only">Loading dashboard</span>
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      {[0, 1, 2, 3].map((key) => (
        <div key={key} className="dash-skeleton h-36" />
      ))}
    </div>
    <div className="dash-skeleton h-96 rounded-[32px]" />
    <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-3">
      {[0, 1, 2].map((key) => (
        <div key={key} className="dash-skeleton h-64" />
      ))}
    </div>
    <div className="grid gap-5 xl:grid-cols-2">
      {[0, 1].map((key) => (
        <div key={key} className="dash-skeleton h-80" />
      ))}
    </div>
  </div>
);
