import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Button from "../components/ui/Button";
import {
  CashChart,
  KpiSpark,
  ProfitChart,
  SalesPurchasesChart,
} from "../components/dashboard/DashboardCharts";
import { DashIcon, IconWell } from "../components/dashboard/DashboardIcons";
import {
  ActivityPanel,
  DashboardSkeleton,
  Figure,
  JournalPanel,
  OutstandingPanel,
  Panel,
  RankingPanel,
  RecordsPanel,
  StockPanel,
} from "../components/dashboard/DashboardPanels";
import accountService from "../api/services/accountService";
import dimensionService from "../api/services/dimensionService";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import {
  formatDay,
  mergeDashboards,
  money,
  toChartRows,
} from "../utils/dashboardData";
import { childMayAccessPath } from "../utils/tenantAccess";

const ALL_COMPANIES = "BOTH";

const PERIODS = [
  { value: "today", label: "Today" },
  { value: "week", label: "This week" },
  { value: "month", label: "This month" },
  { value: "all", label: "All time" },
];

const periodLabel = (value) =>
  PERIODS.find((period) => period.value === value)?.label || "All time";

const extractErrorMessage = (error) => {
  const data = error?.response?.data;
  if (!data) return "Failed to load dashboard";
  if (typeof data === "string") return data;
  return data.message || data.detail || "Failed to load dashboard";
};

const titleCase = (value) =>
  String(value || "")
    .replaceAll("_", " ")
    .toLowerCase()
    .replace(/\b\w/g, (char) => char.toUpperCase());

/* ─── title, company, period and refresh controls ───────────── */
const DashboardHeader = ({
  title,
  today,
  companies,
  scope,
  onScopeChange,
  period,
  onPeriodChange,
  onRefresh,
  loading,
}) => (
  <header className="dash-card flex flex-col gap-4 p-5 sm:p-6 xl:flex-row xl:items-center xl:justify-between">
    <div className="min-w-0">
      <p className="text-[11px] font-bold uppercase tracking-[0.22em] text-blue-500">
        Overview
      </p>
      <h1 className="mt-1 text-2xl font-extrabold tracking-tight text-slate-900 dark:text-white sm:text-3xl">
        {title}
      </h1>
      <p className="mt-1.5 text-sm text-slate-500 dark:text-slate-400">
        {today
          ? `As of ${formatDay(today, { weekday: "long", month: "long" })}`
          : "Business overview"}
      </p>
    </div>

    <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row sm:flex-wrap sm:items-center">
      <div className="flex items-center gap-2">
        {companies.length > 1 ? (
          <select
            className="dash-control h-10 min-w-0 flex-1 px-3 text-sm! font-semibold! outline-none transition focus:border-blue-400 focus:ring-2 focus:ring-blue-100 dark:focus:ring-blue-900/40 sm:flex-none"
            value={scope}
            onChange={(event) => onScopeChange(event.target.value)}
            aria-label="Company"
          >
            <option value={ALL_COMPANIES}>All companies</option>
            {companies.map((company) => (
              <option key={company.code} value={company.code}>
                {company.name || company.code}
              </option>
            ))}
          </select>
        ) : null}

        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
          aria-label="Refresh dashboard"
          title="Refresh"
          className="dash-control ml-auto flex h-10 w-10 shrink-0 items-center justify-center text-slate-600 transition-colors hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-blue-500 disabled:cursor-wait dark:text-slate-300 dark:hover:text-white sm:ml-0"
        >
          <DashIcon
            name="refresh"
            className={`h-4 w-4 ${loading ? "motion-safe:animate-spin" : ""}`}
          />
        </button>
      </div>

      <div
        role="group"
        aria-label="Period"
        className="dash-control flex h-10 max-w-full overflow-x-auto p-1"
      >
        {PERIODS.map(({ value, label }) => (
          <button
            key={value}
            type="button"
            aria-pressed={period === value}
            onClick={() => onPeriodChange(value)}
            className={`whitespace-nowrap rounded-xl px-2.5 text-[13px]! font-semibold! transition-colors focus-visible:outline-2 focus-visible:outline-blue-500 sm:px-3.5 ${
              period === value
                ? "bg-gradient-to-r from-blue-600 to-cyan-500 text-white shadow-[0_10px_20px_-12px_rgba(37,99,235,0.9)]"
                : "text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-white"
            }`}
          >
            {label}
          </button>
        ))}
      </div>
    </div>
  </header>
);

const KpiCard = ({ label, value, note, icon, accent, rows, sparkKey }) => (
  <article
    className="dash-card dash-kpi p-5"
    style={{ "--kpi-accent": accent }}
  >
    <div className="flex items-start justify-between gap-3">
      <div className="min-w-0">
        <p className="text-sm font-semibold text-slate-500 dark:text-slate-400">{label}</p>
        <p className="mt-2 text-[1.55rem] font-extrabold tracking-tight tabular-nums text-slate-900 [overflow-wrap:anywhere] dark:text-white">
          {value}
        </p>
        {note ? (
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{note}</p>
        ) : null}
      </div>
      <IconWell name={icon} accent={accent} />
    </div>
    <KpiSpark data={rows} dataKey={sparkKey} color={accent} />
  </article>
);

/* ─── headline figures beside the sales/purchases chart ─────── */
const HeroPanel = ({ kpis, label, rows }) => {
  const isLoss = Number(kpis?.total_profit || 0) < 0;
  return (
    <section className="dash-hero grid gap-6 p-5 sm:p-7 lg:grid-cols-[minmax(240px,1fr)_minmax(0,2.3fr)] lg:gap-8 lg:p-8">
      <div className="flex min-w-0 flex-col">
        <div className="inline-flex w-fit items-center gap-2 rounded-full border border-white/10 bg-white/8 px-3 py-1 text-xs font-semibold text-slate-200">
          <DashIcon name={isLoss ? "alert" : "profit"} className="h-3.5 w-3.5" />
          {isLoss ? "Loss" : "Profit"}, {label.toLowerCase()}
        </div>
        <p
          className={`mt-4 text-[clamp(1.9rem,2.6vw,2.85rem)] font-extrabold leading-tight tracking-tight tabular-nums [overflow-wrap:anywhere] ${
            isLoss ? "text-rose-400" : "text-white"
          }`}
        >
          {money(kpis?.total_profit)}
        </p>
        <p className="mt-1 text-sm text-slate-300/80">Revenue minus cost of goods</p>

        <dl className="mt-8 grid grid-cols-2 gap-4 border-t border-white/10 pt-6 lg:mt-auto lg:grid-cols-1">
          <Figure
            label="Sales"
            value={money(kpis?.total_sales)}
            color="var(--dash-in)"
            tone="hero"
          />
          <Figure
            label="Purchases"
            value={money(kpis?.total_purchases)}
            color="var(--dash-out)"
            tone="hero"
          />
        </dl>
      </div>

      <div className="dash-hero-chart min-w-0 p-4 sm:p-5">
        <div className="mb-3 flex items-center justify-between gap-3">
          <h3 className="text-sm font-semibold text-slate-200">
            Sales and purchases, last 6 months
          </h3>
          <div className="hidden items-center gap-3 text-xs font-semibold text-slate-300 sm:flex">
            <span className="flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-[var(--dash-in)]" />
              Sales
            </span>
            <span className="flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-[var(--dash-out)]" />
              Purchases
            </span>
          </div>
        </div>
        <SalesPurchasesChart data={rows} />
      </div>
    </section>
  );
};

/* ─── Main page ─────────────────────────────────────────────── */
const DashboardPage = () => {
  const { tenantId, allowedDimensions, isTenantChild, uiPermissions } = useAuth();
  const toast = useToast();
  const [view, setView] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [period, setPeriod] = useState("all");
  const [scope, setScope] = useState(ALL_COMPANIES);
  const [dimensions, setDimensions] = useState([]);
  const allTimeCache = useRef(new Map());
  const latestRequest = useRef(0);
  const toastRef = useRef(toast);

  useEffect(() => {
    toastRef.current = toast;
  }, [toast]);

  useEffect(() => {
    dimensionService
      .list()
      .then((items) => setDimensions(items || []))
      .catch(() => setDimensions(allowedDimensions || []));
  }, [allowedDimensions]);

  const companies = dimensions.length ? dimensions : allowedDimensions || [];
  const scopeKey =
    scope === ALL_COMPANIES
      ? companies.map((company) => company.code).join("|")
      : scope;

  const loadDashboard = useCallback(async () => {
    if (!scopeKey) return;
    const requestId = ++latestRequest.current;
    const isStale = () => requestId !== latestRequest.current;
    const fetchPeriod = async (value) => {
      const results = await Promise.all(
        scopeKey
          .split("|")
          .map((code) => accountService.getDashboardOverview(code, value)),
      );
      return results.reduce((merged, next) => mergeDashboards(merged, next));
    };

    setLoading(true);
    setError("");
    try {
      // The API applies the period to everything, which would empty the
      // 6-month charts and stock value. Those always use the all-time figures.
      const [current, allTime] = await Promise.all([
        fetchPeriod(period),
        period === "all"
          ? null
          : (allTimeCache.current.get(scopeKey) ?? fetchPeriod("all")),
      ]);
      if (isStale()) return;
      const standing = allTime ?? current;
      allTimeCache.current.set(scopeKey, standing);
      setView({ current, standing });
    } catch (loadError) {
      if (isStale()) return;
      const message = extractErrorMessage(loadError);
      setError(message);
      toastRef.current.error(message);
    } finally {
      if (!isStale()) setLoading(false);
    }
  }, [scopeKey, period]);

  useEffect(() => {
    loadDashboard();
  }, [loadDashboard]);

  const refresh = () => {
    allTimeCache.current.clear();
    loadDashboard();
  };

  const rows = useMemo(
    () =>
      toChartRows(view?.standing.monthly_trends).map((row) => ({
        ...row,
        net: row.receipts - row.payments,
      })),
    [view],
  );

  const companyName = (code) =>
    companies.find((company) => company.code === code)?.name || titleCase(code);
  const title =
    scope !== ALL_COMPANIES
      ? companyName(scope)
      : companies.length > 1
        ? "All companies"
        : companyName(companies[0]?.code || tenantId) || "Dashboard";

  const renderContent = () => {
    if (error) {
      return (
        <div className="dash-card flex flex-col items-start gap-4 p-5 sm:p-6">
          <p className="text-sm font-medium text-rose-700 dark:text-rose-300">{error}</p>
          <Button variant="secondary" onClick={refresh}>
            Try again
          </Button>
        </div>
      );
    }
    if (!view) {
      if (loading || scopeKey) return <DashboardSkeleton />;
      return (
        <div className="dash-card p-5 text-sm text-slate-500 dark:text-slate-400 sm:p-6">
          No dashboard data available.
        </div>
      );
    }

    const { current, standing } = view;
    const kpis = current.kpis || {};
    // Labels follow the loaded data, not the control, so they never disagree
    // while a new period is still loading.
    const label = periodLabel(current.period);
    const isAllTime = current.period === "all";
    const netCash =
      Number(kpis.receipts_this_month || 0) - Number(kpis.payments_this_month || 0);
    // Rankings and record counts are not combined across companies.
    const singleCompanyNote = scopeKey.includes("|")
      ? `, ${companyName(current.tenant_id)} only`
      : "";

    return (
      <div
        aria-busy={loading}
        className={`space-y-5 transition-opacity duration-200 ${loading ? "opacity-60" : ""}`}
      >
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <KpiCard
            label="Sales"
            value={money(kpis.total_sales)}
            note={label}
            icon="sales"
            accent="var(--dash-in)"
            rows={rows}
            sparkKey="sales"
          />
          <KpiCard
            label="Purchases"
            value={money(kpis.total_purchases)}
            note={label}
            icon="purchases"
            accent="var(--dash-out)"
            rows={rows}
            sparkKey="purchases"
          />
          <KpiCard
            label={Number(kpis.total_profit || 0) < 0 ? "Loss" : "Profit"}
            value={money(kpis.total_profit)}
            note={label}
            icon="profit"
            accent="var(--dash-gain)"
            rows={rows}
            sparkKey="profit"
          />
          <KpiCard
            label="Net cash"
            value={money(netCash)}
            note={`Received minus paid, ${label.toLowerCase()}`}
            icon="cash"
            accent="var(--dash-stock)"
            rows={rows}
            sparkKey="net"
          />
        </div>

        <HeroPanel kpis={kpis} label={label} rows={rows} />

        <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-3">
          <OutstandingPanel
            receivables={kpis.receivables_outstanding}
            payables={kpis.payables_outstanding}
            note={isAllTime ? "All unpaid invoices" : `Invoices dated ${label.toLowerCase()}`}
          />
          <StockPanel stock={standing.stock_mix} />
          <div className="grid md:col-span-2 xl:col-span-1">
            <JournalPanel journal={current.journal_health} note={label} />
          </div>
        </div>

        <div className="grid gap-5 xl:grid-cols-[1.25fr_1fr]">
          <Panel
            title="Cash movement"
            note={`Totals: ${label.toLowerCase()}. Chart: last 6 months.`}
            icon="cash"
            accent="var(--dash-in)"
          >
            <dl className="mb-6 grid gap-3 sm:grid-cols-3">
              <div className="rounded-2xl bg-slate-50/90 px-3.5 py-3 dark:bg-slate-950/40">
                <Figure
                  label="Received"
                  value={money(kpis.receipts_this_month)}
                  color="var(--dash-in)"
                />
              </div>
              <div className="rounded-2xl bg-slate-50/90 px-3.5 py-3 dark:bg-slate-950/40">
                <Figure
                  label="Paid"
                  value={money(kpis.payments_this_month)}
                  color="var(--dash-out)"
                />
              </div>
              <div className="rounded-2xl bg-slate-50/90 px-3.5 py-3 dark:bg-slate-950/40">
                <Figure label="Net" value={money(netCash)} />
              </div>
            </dl>
            <CashChart data={rows} />
          </Panel>
          <Panel
            title="Profit by month"
            note="Last 6 months"
            icon="profit"
            accent="var(--dash-gain)"
          >
            <div className="mt-auto">
              <ProfitChart data={rows} />
            </div>
          </Panel>
        </div>

        <div className="grid items-start gap-5 xl:grid-cols-[1.25fr_1fr]">
          <ActivityPanel items={current.recent_activity || []} note={label} />
          <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-1">
            <RankingPanel
              title="Top customers"
              note={`By sales, ${label.toLowerCase()}${singleCompanyNote}`}
              items={current.top_customers || []}
              color="var(--dash-in)"
              icon="customers"
              emptyText="No sales in this period."
            />
            <RankingPanel
              title="Top suppliers"
              note={`By purchases, ${label.toLowerCase()}${singleCompanyNote}`}
              items={current.top_suppliers || []}
              color="var(--dash-out)"
              icon="suppliers"
              emptyText="No purchases in this period."
            />
          </div>
        </div>

        <RecordsPanel
          counts={standing.counts}
          note={`Total on file${singleCompanyNote}`}
          canOpen={(path) => childMayAccessPath(isTenantChild, uiPermissions, path)}
        />
      </div>
    );
  };

  return (
    <div className="dash space-y-5">
      <DashboardHeader
        title={title}
        today={view?.current.today}
        companies={companies}
        scope={scope}
        onScopeChange={setScope}
        period={period}
        onPeriodChange={setPeriod}
        onRefresh={refresh}
        loading={loading}
      />
      {renderContent()}
    </div>
  );
};

export default DashboardPage;
