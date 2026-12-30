import { useEffect, useState } from "react";
import Card from "../../components/ui/Card";
import Button from "../../components/ui/Button";
import SearchableSelect from "../../components/ui/SearchableSelect";
import StateView from "../../components/StateView";
import accountService from "../../api/services/accountService";
import dimensionService from "../../api/services/dimensionService";
import warehouseService from "../../api/services/warehouseService";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import ReportPrintWrapper from "../../components/print/ReportPrintWrapper";
import { formatDecimal } from "../../utils/format";
import SortableReportTable from "./shared/SortableReportTable";
import {
  extractErrorMessage,
  resolveReportTenant,
  selectClassName,
} from "./shared/reportHelpers";
import { sourceDocumentPath, ReportLink } from "./shared/reportLinks";

const money = (value) => formatDecimal(value);

const CATEGORY_OPTIONS = [
  { value: "both", label: "Both (Raw Materials + Products)" },
  { value: "finished_goods", label: "Products only" },
  { value: "raw_materials", label: "Raw Materials only" },
];

const InventoryLedgerReportPage = () => {
  const toast = useToast();
  const { tenantId } = useAuth();
  const [dimensions, setDimensions] = useState([]);
  const [warehouses, setWarehouses] = useState([]);
  const [loadingSetup, setLoadingSetup] = useState(false);
  const [loadingReport, setLoadingReport] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [error, setError] = useState("");
  const [report, setReport] = useState(null);
  const [history, setHistory] = useState(null);
  const [selectedItem, setSelectedItem] = useState(null);
  const [form, setForm] = useState({
    tenantScope: tenantId,
    itemCategory: "finished_goods",
    warehouseId: "",
    fromDate: "",
    toDate: "",
  });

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
        const warehouseItems = await warehouseService.options(scopeTenant);
        setWarehouses(warehouseItems || []);
      } catch {
        setWarehouses([]);
      } finally {
        setLoadingSetup(false);
      }
    };
    loadSetup();
  }, [dimensions, form.tenantScope, tenantId]);

  const handleChange = (field, value) => {
    setForm((current) => ({ ...current, [field]: value }));
  };

  const handleGenerate = async (event) => {
    event.preventDefault();
    setError("");
    if (form.fromDate && form.toDate && form.fromDate > form.toDate) {
      toast.error("From date cannot be after to date");
      return;
    }

    setLoadingReport(true);
    setHistory(null);
    setSelectedItem(null);
    try {
      const params = {
        tenant_scope: form.tenantScope,
        item_category: form.itemCategory,
      };
      if (form.warehouseId) params.warehouse_id = form.warehouseId;
      if (form.fromDate) params.from_date = form.fromDate;
      if (form.toDate) params.to_date = form.toDate;
      const response = await accountService.getInventoryLedgerReport(
        params,
        form.tenantScope === "BOTH" ? tenantId : form.tenantScope,
      );
      setReport(response);
    } catch (reportError) {
      const message =
        extractErrorMessage(reportError) || "Failed to generate inventory ledger";
      setError(message);
      toast.error(message);
      setReport(null);
    } finally {
      setLoadingReport(false);
    }
  };

  const openHistory = async (row) => {
    setSelectedItem(row);
    setLoadingHistory(true);
    try {
      const params = {
        tenant_scope: form.tenantScope,
        item_type: row.item_type,
        item_id: row.item_id,
      };
      if (form.warehouseId) params.warehouse_id = form.warehouseId;
      if (form.fromDate) params.from_date = form.fromDate;
      if (form.toDate) params.to_date = form.toDate;
      const response = await accountService.getItemLedgerReport(
        params,
        form.tenantScope === "BOTH" ? tenantId : form.tenantScope,
      );
      setHistory(response);
    } catch (historyError) {
      toast.error(
        extractErrorMessage(historyError) || "Failed to load product history",
      );
      setHistory(null);
    } finally {
      setLoadingHistory(false);
    }
  };

  const summary = report?.summary || {};

  return (
    <div className="space-y-6">
      <Card className="space-y-5">
        <div>
          <h2 className="text-xl font-bold text-slate-900 dark:text-slate-100">
            Inventory Ledger
          </h2>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Overall product history with quantity in, quantity out, and balance.
          </p>
        </div>

        <form
          className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-6 md:items-end"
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
          <div className="space-y-1">
            <label className="block text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Items
            </label>
            <select
              className={selectClassName}
              value={form.itemCategory}
              onChange={(event) => handleChange("itemCategory", event.target.value)}
            >
              {CATEGORY_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>
          <SearchableSelect
            label="Warehouse"
            value={form.warehouseId}
            disabled={loadingSetup}
            options={warehouses}
            onChange={(warehouseId) => handleChange("warehouseId", warehouseId)}
            getOptionLabel={(warehouse) => warehouse.name || "Warehouse"}
            placeholder="All warehouses"
          />
          <div className="space-y-1">
            <label className="block text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              From Date
            </label>
            <input
              type="date"
              className={selectClassName}
              value={form.fromDate}
              onChange={(event) => handleChange("fromDate", event.target.value)}
            />
          </div>
          <div className="space-y-1">
            <label className="block text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              To Date
            </label>
            <input
              type="date"
              className={selectClassName}
              value={form.toDate}
              onChange={(event) => handleChange("toDate", event.target.value)}
            />
          </div>
          <Button type="submit" disabled={loadingSetup || loadingReport}>
            {loadingReport ? "Generating…" : "Generate Report"}
          </Button>
        </form>
      </Card>

      <StateView
        loading={loadingReport}
        error={error}
        isEmpty={!loadingReport && !error && !report}
        emptyMessage="Generate the report to view product in, out, and balance."
      >
        {report ? (
          <ReportPrintWrapper
            title="Inventory Ledger"
            subtitle={`${report.from_date || "Beginning"} to ${report.to_date || "Latest"}`}
            orientation="landscape"
          >
            <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,0.9fr)]">
              <Card className="space-y-4">
                <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                  <div className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 dark:border-slate-700 dark:bg-slate-900/50">
                    <p className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
                      Items
                    </p>
                    <p className="mt-1 text-lg font-extrabold">
                      {summary.item_count || 0}
                    </p>
                  </div>
                  <div className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 dark:border-slate-700 dark:bg-slate-900/50">
                    <p className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
                      In
                    </p>
                    <p className="mt-1 text-lg font-extrabold">{money(summary.qty_in)}</p>
                  </div>
                  <div className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 dark:border-slate-700 dark:bg-slate-900/50">
                    <p className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
                      Out
                    </p>
                    <p className="mt-1 text-lg font-extrabold">{money(summary.qty_out)}</p>
                  </div>
                  <div className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 dark:border-slate-700 dark:bg-slate-900/50">
                    <p className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
                      Balance
                    </p>
                    <p className="mt-1 text-lg font-extrabold">
                      {money(summary.closing_quantity)}
                    </p>
                  </div>
                </div>

                <SortableReportTable
                  title="Products"
                  rows={report.rows || []}
                  columns={[
                    {
                      key: "item_name",
                      label: "Product",
                      strong: true,
                      render: (row) => (
                        <button
                          type="button"
                          className="font-semibold text-blue-700 hover:underline dark:text-blue-300"
                          onClick={() => openHistory(row)}
                        >
                          {row.item_name}
                        </button>
                      ),
                    },
                    { key: "item_code", label: "SKU" },
                    { key: "unit", label: "Unit" },
                    {
                      key: "qty_in",
                      label: "In",
                      align: "right",
                      render: (row) => money(row.qty_in),
                    },
                    {
                      key: "qty_out",
                      label: "Out",
                      align: "right",
                      render: (row) => money(row.qty_out),
                    },
                    {
                      key: "closing_quantity",
                      label: "Balance",
                      align: "right",
                      render: (row) => money(row.closing_quantity),
                    },
                  ]}
                  emptyMessage="No inventory movement found."
                  initialSort={{ key: "item_name", direction: "asc" }}
                />
              </Card>

              <Card className="space-y-4">
                <div>
                  <h3 className="text-lg font-bold text-slate-900 dark:text-slate-100">
                    {selectedItem?.item_name || "Product history"}
                  </h3>
                  <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
                    Click a product to see its in, out, and running balance.
                  </p>
                </div>
                {loadingHistory ? (
                  <p className="text-sm text-slate-500">Loading history…</p>
                ) : history ? (
                  <SortableReportTable
                    title="History"
                    rows={history.rows || []}
                    columns={[
                      { key: "date", label: "Date" },
                      {
                        key: "voucher_number",
                        label: "Document",
                        render: (row) => (
                          <ReportLink
                            to={sourceDocumentPath(row.source_type, row.source_id)}
                            title="Open document"
                          >
                            {row.voucher_number || row.document_type}
                          </ReportLink>
                        ),
                      },
                      { key: "document_type", label: "Type" },
                      {
                        key: "qty_in",
                        label: "In",
                        align: "right",
                        render: (row) => money(row.qty_in),
                      },
                      {
                        key: "qty_out",
                        label: "Out",
                        align: "right",
                        render: (row) => money(row.qty_out),
                      },
                      {
                        key: "running_quantity",
                        label: "Balance",
                        align: "right",
                        render: (row) => money(row.running_quantity),
                      },
                    ]}
                    emptyMessage="No history for this product."
                    initialSort={{ key: "date", direction: "asc" }}
                  />
                ) : (
                  <p className="text-sm text-slate-500">
                    Select a product from the ledger to view its history.
                  </p>
                )}
              </Card>
            </div>
          </ReportPrintWrapper>
        ) : null}
      </StateView>
    </div>
  );
};

export default InventoryLedgerReportPage;
