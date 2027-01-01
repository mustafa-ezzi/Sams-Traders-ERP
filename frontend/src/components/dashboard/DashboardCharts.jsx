import { useEffect, useState } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { money, moneyShort } from "../../utils/dashboardData";

/* Colours come from the .dash variables in index.css, so every chart follows
   the theme: blue is money in, amber is money out, green/rose is profit/loss. */

const MARGIN = { top: 12, right: 12, left: 0, bottom: 0 };

const axisTick = { fill: "var(--dash-axis)", fontSize: 12, fontWeight: 500 };

const useReduceMotion = () => {
  const [reduce, setReduce] = useState(false);
  useEffect(() => {
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReduce(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  return reduce;
};

const ChartTooltip = ({ active, payload }) => {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-2xl border border-white/10 bg-[#0d1424]/95 px-3.5 py-2.5 text-white shadow-xl shadow-black/30 backdrop-blur-md">
      <p className="mb-1.5 text-xs font-medium text-slate-300">
        {payload[0].payload.month}
      </p>
      {payload.map((entry) => (
        <p
          key={entry.dataKey}
          className="flex items-baseline justify-between gap-6 text-sm"
        >
          <span className="flex items-center gap-2 text-slate-300">
            <span
              className="h-2 w-2 rounded-full"
              style={{ background: entry.color || entry.fill }}
            />
            {entry.name}
          </span>
          <span className="font-bold tabular-nums">{money(entry.value)}</span>
        </p>
      ))}
    </div>
  );
};

const gridAndAxes = [
  <CartesianGrid
    key="grid"
    stroke="var(--dash-grid)"
    vertical={false}
    strokeDasharray="4 8"
  />,
  <XAxis
    key="x"
    dataKey="label"
    tick={axisTick}
    axisLine={false}
    tickLine={false}
    tickMargin={10}
  />,
  <YAxis
    key="y"
    tickFormatter={moneyShort}
    tick={axisTick}
    axisLine={false}
    tickLine={false}
    tickCount={5}
    width={84}
  />,
];

export const KpiSpark = ({ data, dataKey, color }) => {
  const reduceMotion = useReduceMotion();
  if (!data?.length) return null;
  const fillId = `dashSpark-${dataKey}`;
  return (
    <div className="mt-3 h-11 min-w-0">
      <ResponsiveContainer width="100%" height={44}>
        <AreaChart data={data} margin={{ top: 4, right: 0, left: 0, bottom: 0 }}>
          <defs>
            <linearGradient id={fillId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.35} />
              <stop offset="100%" stopColor={color} stopOpacity={0} />
            </linearGradient>
          </defs>
          <Area
            type="monotone"
            dataKey={dataKey}
            stroke={color}
            strokeWidth={2}
            fill={`url(#${fillId})`}
            dot={false}
            isAnimationActive={!reduceMotion}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
};

export const SalesPurchasesChart = ({ data }) => {
  const reduceMotion = useReduceMotion();
  return (
    <ResponsiveContainer width="100%" height={280} minWidth={0}>
      <AreaChart data={data} margin={MARGIN}>
        <defs>
          <linearGradient id="dashSalesFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--dash-in)" stopOpacity={0.42} />
            <stop offset="100%" stopColor="var(--dash-in)" stopOpacity={0} />
          </linearGradient>
          <linearGradient id="dashPurchasesFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--dash-out)" stopOpacity={0.22} />
            <stop offset="100%" stopColor="var(--dash-out)" stopOpacity={0} />
          </linearGradient>
        </defs>
        {gridAndAxes}
        <Tooltip
          content={<ChartTooltip />}
          cursor={{ stroke: "var(--dash-axis)", strokeOpacity: 0.45 }}
        />
        <Area
          type="monotone"
          dataKey="sales"
          name="Sales"
          stroke="var(--dash-in)"
          strokeWidth={3}
          fill="url(#dashSalesFill)"
          activeDot={{ r: 5, strokeWidth: 0, fill: "var(--dash-in)" }}
          isAnimationActive={!reduceMotion}
        />
        <Area
          type="monotone"
          dataKey="purchases"
          name="Purchases"
          stroke="var(--dash-out)"
          strokeWidth={2.5}
          fill="url(#dashPurchasesFill)"
          activeDot={{ r: 5, strokeWidth: 0, fill: "var(--dash-out)" }}
          isAnimationActive={!reduceMotion}
        />
      </AreaChart>
    </ResponsiveContainer>
  );
};

export const CashChart = ({ data }) => {
  const reduceMotion = useReduceMotion();
  return (
    <ResponsiveContainer width="100%" height={240} minWidth={0}>
      <BarChart data={data} margin={MARGIN} barGap={5} barCategoryGap="28%">
        <defs>
          <linearGradient id="dashReceiptsBar" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--dash-in)" />
            <stop offset="100%" stopColor="var(--dash-in)" stopOpacity={0.62} />
          </linearGradient>
          <linearGradient id="dashPaymentsBar" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--dash-out)" />
            <stop offset="100%" stopColor="var(--dash-out)" stopOpacity={0.62} />
          </linearGradient>
        </defs>
        {gridAndAxes}
        <Tooltip content={<ChartTooltip />} cursor={{ fill: "var(--dash-hover)" }} />
        <Bar
          dataKey="receipts"
          name="Received"
          fill="url(#dashReceiptsBar)"
          radius={[8, 8, 0, 0]}
          maxBarSize={22}
          isAnimationActive={!reduceMotion}
        />
        <Bar
          dataKey="payments"
          name="Paid"
          fill="url(#dashPaymentsBar)"
          radius={[8, 8, 0, 0]}
          maxBarSize={22}
          isAnimationActive={!reduceMotion}
        />
      </BarChart>
    </ResponsiveContainer>
  );
};

export const ProfitChart = ({ data }) => {
  const reduceMotion = useReduceMotion();
  return (
    <ResponsiveContainer width="100%" height={240} minWidth={0}>
      <BarChart data={data} margin={MARGIN} barCategoryGap="32%">
        <defs>
          <linearGradient id="dashGainBar" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--dash-gain)" />
            <stop offset="100%" stopColor="var(--dash-gain)" stopOpacity={0.62} />
          </linearGradient>
          <linearGradient id="dashLossBar" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--dash-loss)" />
            <stop offset="100%" stopColor="var(--dash-loss)" stopOpacity={0.62} />
          </linearGradient>
        </defs>
        {gridAndAxes}
        <Tooltip content={<ChartTooltip />} cursor={{ fill: "var(--dash-hover)" }} />
        <ReferenceLine y={0} stroke="var(--dash-axis)" strokeOpacity={0.55} />
        <Bar
          dataKey="profit"
          name="Profit"
          radius={[8, 8, 0, 0]}
          maxBarSize={36}
          isAnimationActive={!reduceMotion}
        >
          {data.map((row) => (
            <Cell
              key={row.month}
              fill={row.profit < 0 ? "url(#dashLossBar)" : "url(#dashGainBar)"}
            />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
};
