import { useEffect, useMemo, useState } from "react";
import Card from "../../components/ui/Card";
import Button from "../../components/ui/Button";
import FormInput from "../../components/ui/FormInput";
import SearchableSelect from "../../components/ui/SearchableSelect";
import StateView from "../../components/StateView";
import accountService from "../../api/services/accountService";
import dimensionService from "../../api/services/dimensionService";
import productService from "../../api/services/productService";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import ReportPrintWrapper from "../../components/print/ReportPrintWrapper";
import { formatDecimal } from "../../utils/format";
import SortableReportTable from "./shared/SortableReportTable";
import { REPORT_PATHS, ReportLink } from "./shared/reportLinks";
import {
  extractErrorMessage,
  resolveReportTenant,
  selectClassName,
} from "./shared/reportHelpers";

const startOfMonth = () => {
  const now = new Date();
  return new Date(now.getFullYear(), now.getMonth(), 1).toISOString().slice(0, 10);
};

const money = (value) => formatDecimal(value);

const TABS = [
  {
    id: "amount",
    label: "By Amount Sold",
    metricKey: "line_net_sales",
    metricLabel: "Amount Sold",
    summaryKey: "line_net_sales",
  },
  {
    id: "quantity",
    label: "By Quantity Sold",
    metricKey: "quantity",
    metricLabel: "Quantity Sold",
    summaryKey: "quantity",
  },
  {
    id: "profit",
    label: "By Profit",
    metricKey: "profit",
    metricLabel: "Profit",
    summaryKey: "profit",
  },
  {
    id: "cogs",
    label: "By COGS",
    metricKey: "cost_total",
    metricLabel: "COGS",
    summaryKey: "cost_total",
  },
];

const SalesPerformanceReportPage = () => {
  const toast = useToast();
  const { tenantId } = useAuth();
  const [dimensions, setDimensions] = useState([]);
  const [products, setProducts] = useState([]);
  const [loadingSetup, setLoadingSetup] = useState(false);
  const [loadingReport, setLoadingReport] = useState(false);
  const [error, setError] = useState("");
  const [report, setReport] = useState(null);
  const [activeTab, setActiveTab] = useState("amount");
  const [form, setForm] = useState({
    tenantScope: tenantId,
    fromDate: startOfMonth(),
    toDate: new Date().toISOString().slice(0, 10),
    productId: "",
  });

  const tab = TABS.find((item) => item.id === activeTab) || TABS[0];

  useEffect(() => {
    dimensionService
      .list()
      .then((items) => setDimensions(items || []))
      .catch(() => setDimensions([]));
  }, []);

  useEffect(() => {
    const loadSetup = async () => {
      if (!form.tenantScope) return;
      if (form.tenantScope === "BOTH" && !dimensions.length) return;
      setLoadingSetup(true);
      try {
        const scopeTenant = resolveReportTenant(
          form.tenantScope,
          tenantId,
          dimensions,
        );
        const productItems = await productService.options(scopeTenant);
        setProducts(productItems || []);
      } catch {
        toast.error("Failed to load report filters");
        setProducts([]);
      } finally {
        setLoadingSetup(false);
      }
    };
    loadSetup();
  }, [dimensions, form.tenantScope, tenantId, toast]);

  const handleChange = (field, value) => {
    setForm((current) => ({ ...current, [field]: value }));
  };

  const handleGenerate = async (event) => {
    event.preventDefault();
    setError("");
    if (!form.fromDate || !form.toDate) {
      toast.error("Please select both from and to dates");
      return;
    }
    if (form.fromDate > form.toDate) {
      toast.error("From date cannot be after to date");
      return;
    }

    setLoadingReport(true);
    try {
      const params = {
        tenant_scope: form.tenantScope,
        from_date: form.fromDate,
        to_date: form.toDate,
      };
      if (form.productId) params.product_id = form.productId;
      const response = await accountService.getSalesReport(
        params,
        form.tenantScope === "BOTH" ? tenantId : form.tenantScope,
      );
      setReport(response);
    } catch (reportError) {
      const message =
        extractErrorMessage(reportError) || "Failed to generate sales report";
      setError(message);
      toast.error(message);
    } finally {
      setLoadingReport(false);
    }
  };

  const productRows = useMemo(() => {
    const rows = [...(report?.product_rows || [])];
    rows.sort(
      (left, right) =>
        Number(right[tab.metricKey] || 0) - Number(left[tab.metricKey] || 0),
    );
    return rows;
  }, [report, tab.metricKey]);

  const timelineRows = report?.daily_rows || [];
  const summary = report?.summary || {};

  return (
    <div className="space-y-6">
      <Card className="space-y-5">
        <div>
          <h2 className="text-xl font-bold text-slate-900 dark:text-slate-100">
            Sales Report
          </h2>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Product sales by amount, quantity, profit, and COGS for the selected dates.
          </p>
        </div>

        <form
          className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-5"
          onSubmit={handleGenerate}
        >
          <div className="space-y-1">
            <label className="block text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Dimension
            </label>
            <select
              className={selectClassName}
              value={form.tenantScope}
              disabled={loadingSetup}
              onChange={(event) => handleChange("tenantScope", event.target.value)}
            >
              {dimensions.map((dimension) => (
                <option key={dimension.code} value={dimension.code}>
                  {dimension.name}
                </option>
              ))}
              <option value="BOTH">All Dimensions</option>
            </select>
          </div>
          <FormInput
            label="From Date"
            type="date"
            required
            value={form.fromDate}
            onChange={(event) => handleChange("fromDate", event.target.value)}
          />
          <FormInput
            label="To Date"
            type="date"
            required
            value={form.toDate}
            onChange={(event) => handleChange("toDate", event.target.value)}
          />
          <SearchableSelect
            label="Product"
            value={form.productId}
            disabled={loadingSetup}
            options={products}
            onChange={(productId) => handleChange("productId", productId)}
            getOptionLabel={(product) =>
              `${product.sku ? `${product.sku} - ` : ""}${product.name || "Product"}`
            }
            placeholder="All products"
          />
          <div className="flex items-end">
            <Button
              type="submit"
              className="w-full"
              disabled={loadingSetup || loadingReport}
            >
              {loadingReport ? "Generating..." : "Generate Report"}
            </Button>
          </div>
        </form>
      </Card>

      <StateView
        loading={loadingReport}
        error={error}
        isEmpty={!loadingReport && !error && !report}
        emptyMessage="Generate the report to view sales data."
      >
        {report ? (
          <ReportPrintWrapper
            title={`Sales Report · ${tab.label}`}
            subtitle={`${report.from_date} to ${report.to_date}`}
            orientation="landscape"
            metaLeft={[
              { label: "Report Type", value: tab.label },
              {
                label: "Range",
                value: `${report.from_date} to ${report.to_date}`,
              },
            ]}
          >
            <div className="space-y-6">
              <div className="flex flex-wrap gap-2">
                {TABS.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setActiveTab(item.id)}
                    className={`rounded-full border px-4 py-2 text-sm font-semibold transition ${
                      activeTab === item.id
                        ? "border-blue-600 bg-blue-600 text-white"
                        : "border-slate-200 bg-white text-slate-600 hover:border-blue-300 hover:text-blue-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300"
                    }`}
                  >
                    {item.label}
                  </button>
                ))}
              </div>

              <Card className="space-y-4">
                <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
                  {TABS.map((item) => (
                    <div
                      key={item.id}
                      className={`rounded-2xl border px-4 py-3 ${
                        activeTab === item.id
                          ? "border-blue-200 bg-blue-50 dark:border-blue-800 dark:bg-blue-950/40"
                          : "border-slate-200 bg-slate-50 dark:border-slate-700 dark:bg-slate-900/50"
                      }`}
                    >
                      <p className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
                        {item.metricLabel}
                      </p>
                      <p className="mt-1 text-2xl font-extrabold text-slate-900 dark:text-slate-100">
                        {money(summary[item.summaryKey])}
                      </p>
                    </div>
                  ))}
                </div>

                <SortableReportTable
                  key={tab.id}
                  title={`Product sales by ${tab.metricLabel}`}
                  rows={productRows}
                  columns={[
                    {
                      key: "product_name",
                      label: "Product",
                      strong: true,
                      render: (row) => (
                        <ReportLink
                          to={REPORT_PATHS.product(row.product_id)}
                          title="Open product"
                        >
                          {row.product_name}
                        </ReportLink>
                      ),
                    },
                    { key: "sku", label: "SKU" },
                    { key: "unit", label: "Unit" },
                    {
                      key: "quantity",
                      label: "Quantity",
                      align: "right",
                      render: (row) => money(row.quantity),
                    },
                    {
                      key: "line_net_sales",
                      label: "Amount Sold",
                      align: "right",
                      render: (row) => money(row.line_net_sales),
                    },
                    {
                      key: "cost_total",
                      label: "COGS",
                      align: "right",
                      render: (row) => money(row.cost_total),
                    },
                    {
                      key: "profit",
                      label: "Profit",
                      align: "right",
                      render: (row) => money(row.profit),
                    },
                  ]}
                  emptyMessage="No product sales found."
                  initialSort={{ key: tab.metricKey, direction: "desc" }}
                />
              </Card>

              <Card className="space-y-4">
                <SortableReportTable
                  title="Daily totals"
                  rows={timelineRows}
                  columns={[
                    { key: "date", label: "Date", strong: true },
                    {
                      key: "quantity",
                      label: "Quantity",
                      align: "right",
                      render: (row) => money(row.quantity),
                    },
                    {
                      key: "line_net_sales",
                      label: "Amount Sold",
                      align: "right",
                      render: (row) => money(row.line_net_sales),
                    },
                    {
                      key: "cost_total",
                      label: "COGS",
                      align: "right",
                      render: (row) => money(row.cost_total),
                    },
                    {
                      key: "profit",
                      label: "Profit",
                      align: "right",
                      render: (row) => money(row.profit),
                    },
                  ]}
                  emptyMessage="No sales found for this date range."
                  initialSort={{ key: "date", direction: "asc" }}
                />
              </Card>
            </div>
          </ReportPrintWrapper>
        ) : null}
      </StateView>
    </div>
  );
};

export default SalesPerformanceReportPage;
