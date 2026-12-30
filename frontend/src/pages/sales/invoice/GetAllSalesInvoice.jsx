import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import Card from "../../../components/ui/Card";
import Button from "../../../components/ui/Button";
import FormInput from "../../../components/ui/FormInput";
import ConfirmModal from "../../../components/ui/ConfirmModal";
import StateView from "../../../components/StateView";
import PageSizeSelect from "../../../components/ui/PageSizeSelect";
import SortableHeader from "../../../components/ui/SortableHeader";
import DimensionPrintButtons from "../../../components/ui/DimensionPrintButtons";
import SalesInvoicePrintModal from "../../../components/sales/SalesInvoicePrintModal";
import { dimensionToCompanyConfig } from "../../../utils/dimensionCompany";
import { formatDisplayDate } from "./salesInvoiceShared";
import salesInvoiceService from "../../../api/services/salesInvoiceService";
import dimensionService from "../../../api/services/dimensionService";
import { formatDecimal } from "../../../utils/format";
import { buildListOrdering } from "../../../utils/listOrdering";
import { usePersistedListState } from "../../../hooks/usePersistedListState";
import { useToast } from "../../../context/ToastContext";
import { useAuth } from "../../../context/AuthContext";
import { canWriteModule } from "../../../utils/tenantAccess";
import IconButton from "../../../components/ui/IconButton";
import MobileDocumentCard from "../../../components/ui/MobileDocumentCard";
import { getReceiptStatus, statusMeta } from "./salesInvoiceShared";

const extractErrorMessage = (error) => {
  const data = error?.response?.data;
  if (!data) return "Something went wrong";
  if (typeof data === "string") return data;
  if (data.message) return data.message;
  if (typeof data.detail === "string") return data.detail;
  const fieldEntry = Object.entries(data).find(
    ([, value]) => typeof value === "string" || Array.isArray(value),
  );
  if (fieldEntry) {
    const [, value] = fieldEntry;
    return Array.isArray(value) ? value.join(", ") : value;
  }
  return "Something went wrong";
};
const orderingFields = {
  invoice: "invoice_number",
  orderRef: "order_reference",
  date: "date",
  customer: "customer__business_name",
  warehouse: "warehouse__name",
  gross: "gross_amount",
  net: "net_amount",
  cogs: "_cost_total",
  profit: "_profit",
  balance: "_balance_amount",
};
const GetAllSalesInvoice = () => {
  const navigate = useNavigate();
  const toast = useToast();
  const { allowedDimensions, tenantId, isTenantChild, uiPermissions } = useAuth();
  const canWrite = canWriteModule("sales_invoices", isTenantChild, uiPermissions);
  const printDimensions = useMemo(
    () =>
      (allowedDimensions || []).filter(
        (dimension) => dimension?.code && dimension.is_active !== false,
      ),
    [allowedDimensions],
  );
  const {
    search,
    page,
    limit,
    sortConfig,
    setSearch,
    setPage,
    setLimit,
    setSortConfig,
  } = usePersistedListState("sales-invoices");
  const [records, setRecords] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [total, setTotal] = useState(0);
  const [deleteId, setDeleteId] = useState("");
  const [printModal, setPrintModal] = useState(null);
  const [printLoadingId, setPrintLoadingId] = useState("");
  const printCancelledRef = useRef(false);
  const loadInvoices = async (
    nextPage = page,
    nextSearch = search,
    nextLimit = limit,
    nextSortConfig = sortConfig,
  ) => {
    setLoading(true);
    setError("");
    try {
      const response = await salesInvoiceService.list({
        page: nextPage,
        limit: nextLimit,
        search: nextSearch,
        ordering: buildListOrdering(nextSortConfig, orderingFields),
      });
      setRecords(response.data || []);
      setTotal(response.total || 0);
      setPage(response.page || nextPage);
    } catch (loadError) {
      setError(
        extractErrorMessage(loadError) || "Failed to load sales invoices",
      );
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => {
    loadInvoices(page, search, limit, sortConfig);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- restore once on mount
  }, []);
  const handleClosePrint = () => {
    printCancelledRef.current = true;
    setPrintModal(null);
  };
  const handleOpenPrint = async (recordId, dimensionCode) => {
    printCancelledRef.current = false;
    setPrintLoadingId(recordId);
    const dimension =
      printDimensions.find((item) => item.code === dimensionCode) ||
      printDimensions.find((item) => item.code === tenantId) ||
      printDimensions[0] ||
      (dimensionCode || tenantId
        ? { code: dimensionCode || tenantId, name: dimensionCode || tenantId }
        : null);
    setPrintModal({
      loading: true,
      invoice: null,
      company: dimensionToCompanyConfig(dimension),
    });
    try {
      let companyDimension = dimension;
      try {
        const items = await dimensionService.list();
        const match =
          (items || []).find((item) => item.code === dimension?.code) ||
          (items || []).find((item) => item.code === tenantId) ||
          (items || [])[0];
        if (match) companyDimension = match;
      } catch {
        // Keep login dimension if lookup fails.
      }
      const inv = await salesInvoiceService.getById(recordId);
      if (printCancelledRef.current) return;
      setPrintModal({
        loading: false,
        invoice: inv,
        company: dimensionToCompanyConfig(companyDimension),
      });
    } catch (printError) {
      if (!printCancelledRef.current) {
        toast.error(
          extractErrorMessage(printError) ||
          "Could not load invoice for printing",
        );
        setPrintModal(null);
      }
    } finally {
      setPrintLoadingId("");
    }
  };

  const confirmDelete = async () => {
    try {
      const response = await salesInvoiceService.remove(deleteId);
      toast.success(response.message || "Sales invoice deleted successfully");
      setDeleteId("");
      await loadInvoices(page, search);
    } catch (deleteError) {
      toast.error(
        extractErrorMessage(deleteError) || "Failed to delete invoice",
      );
    }
  };
  const handlePageSizeChange = (value) => {
    setLimit(value);
    loadInvoices(1, search, value, sortConfig);
  };
  const handleSort = (key) => {
    const nextSortConfig = {
      key,
      direction:
        sortConfig.key === key && sortConfig.direction === "asc"
          ? "desc"
          : "asc",
    };
    setSortConfig(nextSortConfig);
    loadInvoices(1, search, limit, nextSortConfig);
  };
  return (
    <div className="space-y-6">
      {" "}
      <Card className="space-y-4">
        {" "}
        <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
          {" "}
          <div>
            {" "}
            <h2 className="text-xl font-bold text-slate-900 dark:text-slate-100">
              Sales Invoices
            </h2>{" "}
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400 dark:text-slate-500">
              {" "}
              Search, review, edit, and remove customer sales records.{" "}
            </p>{" "}
          </div>{" "}
          <div className="flex flex-wrap items-center gap-2">
            {" "}
            {canWrite ? (
              <Link to="/sales-invoices/create">
                <Button type="button">New invoice</Button>
              </Link>
            ) : null}
            <FormInput
              placeholder="Search invoice, customer, warehouse"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  setPage(1);
                  loadInvoices(1, search);
                }
              }}
            />{" "}
            <Button
              variant="secondary"
              onClick={() => {
                setPage(1);
                loadInvoices(1, search);
              }}
            >
              {" "}
              Search{" "}
            </Button>{" "}
          </div>{" "}
        </div>{" "}
        <StateView
          loading={loading}
          error={error}
          isEmpty={!loading && !error && records.length === 0}
          emptyMessage="No sales invoices found yet."
        >
          {" "}
          <div className="space-y-3 md:hidden">
            {records.map((record) => {
              const status = getReceiptStatus(record);
              const meta = statusMeta[status];
              return (
                <MobileDocumentCard
                  key={record.id}
                  title={record.customer?.business_name}
                  number={record.invoice_number}
                  date={formatDisplayDate(record.date)}
                  address={record.customer?.address}
                  statusLabel={meta?.label || status}
                  statusClassName={meta?.iconWrap || ""}
                  amounts={[
                    { label: "Gross", value: formatDecimal(record.grossAmount) },
                    {
                      label: "Net",
                      value: formatDecimal(record.netAmount),
                      className: "text-blue-600 dark:text-blue-400",
                    },
                    {
                      label: "Balance",
                      value: formatDecimal(record.balanceAmount),
                      className: "text-amber-600",
                    },
                    { label: "COGS", value: formatDecimal(record.costTotal) },
                  ]}
                  actions={
                    <>
                      <DimensionPrintButtons
                        dimensions={printDimensions}
                        recordId={record.id}
                        disabled={printLoadingId === record.id}
                        onPrint={handleOpenPrint}
                      />
                      {canWrite ? (
                        <>
                          <IconButton
                            icon="edit"
                            label="Edit invoice"
                            onClick={() =>
                              navigate(`/sales-invoices/${record.id}/edit`)
                            }
                          />
                          <IconButton
                            icon="delete"
                            label="Delete invoice"
                            onClick={() => setDeleteId(record.id)}
                          />
                        </>
                      ) : null}
                    </>
                  }
                />
              );
            })}
          </div>
          <div className="hidden overflow-hidden rounded-[24px] border border-slate-200 dark:border-slate-700 md:block">
            {" "}
            <div className="overflow-x-auto">
              {" "}
              <table className="min-w-full divide-y divide-slate-200 text-sm">
                {" "}
                <thead className="bg-slate-50 dark:bg-slate-900/60 text-left text-xs font-bold uppercase tracking-[0.2em] text-slate-500 dark:text-slate-400 dark:text-slate-500">
                  {" "}
                  <tr>
                    {" "}
                    <SortableHeader className="px-4 py-3" label="Invoice" sortKey="invoice" sortConfig={sortConfig} onSort={handleSort} />
                    <SortableHeader className="px-4 py-3" label="Order Ref" sortKey="orderRef" sortConfig={sortConfig} onSort={handleSort} />
                    <SortableHeader className="px-4 py-3" label="Date" sortKey="date" sortConfig={sortConfig} onSort={handleSort} />
                    <SortableHeader className="px-4 py-3" label="Customer" sortKey="customer" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <SortableHeader className="px-4 py-3" label="Warehouse" sortKey="warehouse" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <SortableHeader className="px-4 py-3" label="Gross" sortKey="gross" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <SortableHeader className="px-4 py-3" label="Net" sortKey="net" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <SortableHeader className="px-4 py-3" label="COGS" sortKey="cogs" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <SortableHeader className="px-4 py-3" label="Balance" sortKey="balance" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <th className="px-4 py-3">Actions</th>{" "}
                  </tr>{" "}
                </thead>{" "}
                <tbody className="divide-y divide-slate-100 dark:divide-slate-700 bg-white dark:bg-slate-800">
                  {" "}
                  {records.map((record) => (
                    <tr key={record.id}>
                      {" "}
                      <td className="px-4 py-3 font-semibold text-slate-900 dark:text-slate-100">
                        {record.invoice_number}
                      </td>
                      <td className="px-4 py-3 text-slate-600 dark:text-slate-300">
                        {record.orderReference || "—"}
                      </td>
                      <td className="px-4 py-3 text-slate-600 dark:text-slate-300">
                        {record.date}
                      </td>
                      <td className="px-4 py-3 text-slate-600 dark:text-slate-300">
                        {" "}
                        {record.customer?.business_name}{" "}
                      </td>{" "}
                      <td className="px-4 py-3 text-slate-600 dark:text-slate-300">
                        {record.warehouse?.name}
                      </td>{" "}
                      <td className="px-4 py-3 text-slate-600 dark:text-slate-300">
                        {" "}
                        {formatDecimal(record.grossAmount)}{" "}
                      </td>{" "}
                      <td className="px-4 py-3 font-semibold text-blue-600 dark:text-blue-400">
                        {" "}
                        {formatDecimal(record.netAmount)}{" "}
                      </td>{" "}
                      <td className="px-4 py-3 font-semibold text-slate-700 dark:text-slate-200">
                        {" "}
                        {formatDecimal(record.costTotal)}{" "}
                      </td>{" "}
                      <td className="px-4 py-3 font-semibold text-amber-600">
                        {" "}
                        {formatDecimal(record.balanceAmount)}{" "}
                      </td>{" "}
                      <td className="px-4 py-3">
                        <div className="inline-flex flex-nowrap items-center gap-1 whitespace-nowrap">
                          <DimensionPrintButtons
                            dimensions={printDimensions}
                            recordId={record.id}
                            disabled={printLoadingId === record.id}
                            onPrint={handleOpenPrint}
                          />
                          {canWrite ? (
                            <>
                              <IconButton
                                icon="edit"
                                label="Edit invoice"
                                onClick={() =>
                                  navigate(`/sales-invoices/${record.id}/edit`)
                                }
                              />
                              <IconButton
                                icon="delete"
                                label="Delete invoice"
                                onClick={() => setDeleteId(record.id)}
                              />
                            </>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  ))}{" "}
                </tbody>{" "}
              </table>{" "}
            </div>{" "}
          </div>{" "}
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <PageSizeSelect
              value={limit}
              onChange={handlePageSizeChange}
              disabled={loading}
            />
            {total > limit ? (
              <div className="flex items-center justify-end gap-3">
                {" "}
                <Button
                  variant="secondary"
                  disabled={page <= 1}
                  onClick={() => loadInvoices(page - 1, search)}
                >
                  {" "}
                  Previous{" "}
                </Button>{" "}
                <span className="text-sm font-medium text-slate-500 dark:text-slate-400 dark:text-slate-500">
                  {" "}
                  Page {page} of {Math.max(1, Math.ceil(total / limit))}{" "}
                </span>{" "}
                <Button
                  variant="secondary"
                  disabled={page >= Math.ceil(total / limit)}
                  onClick={() => loadInvoices(page + 1, search)}
                >
                  {" "}
                  Next{" "}
                </Button>{" "}
              </div>
            ) : null}{" "}
          </div>
        </StateView>{" "}
      </Card>{" "}
      <ConfirmModal
        open={Boolean(deleteId)}
        title="Delete Sales Invoice"
        description="This will remove the invoice and restore its sold quantities back into warehouse stock."
        onCancel={() => setDeleteId("")}
        onConfirm={confirmDelete}
      />{" "}
      {printModal ? (
        <SalesInvoicePrintModal
          invoice={printModal.invoice}
          company={printModal.company}
          loading={printModal.loading}
          onClose={handleClosePrint}
          formatDisplayDate={formatDisplayDate}
        />
      ) : null}
    </div>
  );
};
export default GetAllSalesInvoice;
