import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import Card from "../../../components/ui/Card";
import Button from "../../../components/ui/Button";
import FormInput from "../../../components/ui/FormInput";
import ConfirmModal from "../../../components/ui/ConfirmModal";
import StateView from "../../../components/StateView";
import PageSizeSelect from "../../../components/ui/PageSizeSelect";
import SortableHeader from "../../../components/ui/SortableHeader";
import purchaseInvoiceService from "../../../api/services/purchaseInvoiceService";
import dimensionService from "../../../api/services/dimensionService";
import { formatDecimal } from "../../../utils/format";
import { buildListOrdering } from "../../../utils/listOrdering";
import { usePersistedListState } from "../../../hooks/usePersistedListState";
import { useToast } from "../../../context/ToastContext";
import { useAuth } from "../../../context/AuthContext";
import { canWriteModule } from "../../../utils/tenantAccess";
import IconButton from "../../../components/ui/IconButton";
import DimensionPrintButtons from "../../../components/ui/DimensionPrintButtons";
import MobileDocumentCard from "../../../components/ui/MobileDocumentCard";
import PurchaseInvoicePrintModal from "../../../components/purchase/PurchaseInvoicePrintModal";
import { dimensionToCompanyConfig } from "../../../utils/dimensionCompany";
import {
  extractErrorMessage,
  formatDisplayDate,
  getPaymentStatus,
  isDuePaymentAlertRow,
  PaymentDetailsEye,
  statusMeta,
  toNumber,
} from "./purchaseInvoiceShared";
const orderingFields = {
  invoice: "invoice_number",
  date: "date",
  due: "due_date",
  supplier: "supplier__business_name",
  warehouse: "warehouse__name",
  gross: "gross_amount",
  received: "_paid_amount",
  balance: "_balance_amount",
  status: "_balance_amount",
};
const GetAllPurchaseInvoice = () => {
  const navigate = useNavigate();
  const toast = useToast();
  const { allowedDimensions, tenantId, isTenantChild, uiPermissions } = useAuth();
  const canWrite = canWriteModule(
    "purchase_invoices",
    isTenantChild,
    uiPermissions,
  );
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
  } = usePersistedListState("purchase-invoices");
  const [records, setRecords] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [total, setTotal] = useState(0);
  const [deleteId, setDeleteId] = useState("");
  const [printModal, setPrintModal] = useState(null);
  const [printLoadingId, setPrintLoadingId] = useState("");
  const printCancelledRef = useRef(false);
  const unpaidPageTotal = useMemo(
    () =>
      records.reduce(
        (sum, row) => sum + Math.max(0, toNumber(row.balanceAmount)),
        0,
      ),
    [records],
  );
  const loadInvoices = async (
    nextPage = page,
    nextSearch = search,
    nextLimit = limit,
    nextSortConfig = sortConfig,
  ) => {
    setLoading(true);
    setError("");
    try {
      const response = await purchaseInvoiceService.list({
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
        extractErrorMessage(loadError) || "Failed to load purchase invoices",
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
      const inv = await purchaseInvoiceService.getById(recordId);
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
      const response = await purchaseInvoiceService.remove(deleteId);
      toast.success(
        response.message || "Purchase invoice deleted successfully",
      );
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
              Purchase Invoices
            </h2>{" "}
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400 dark:text-slate-500">
              {" "}
              Search, review, edit, and remove supplier purchase records.{" "}
            </p>{" "}
          </div>{" "}
          <div className="flex flex-wrap items-center gap-2">
            {" "}
            {canWrite ? (
              <Link to="/purchase-invoices/create">
                <Button type="button">New invoice</Button>
              </Link>
            ) : null}
            <FormInput
              placeholder="Search invoice, supplier, warehouse"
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
          emptyMessage="No purchase invoices found yet."
        >
          {" "}
          {!loading && !error && records.length > 0 ? (
            <p className="rounded-2xl border border-indigo-100 bg-indigo-50/80 px-4 py-3 text-sm font-semibold text-indigo-900">
              {" "}
              Unpaid balance (this page):{" "}
              <span className="text-indigo-700">
                {formatDecimal(unpaidPageTotal)}
              </span>{" "}
              <span className="ml-2 font-normal text-indigo-600/90">
                {" "}
                Rows with outstanding balance blink red when the due date is
                tomorrow or overdue.{" "}
              </span>{" "}
            </p>
          ) : null}{" "}
          <div className="space-y-3 md:hidden">
            {records.map((record) => {
              const status = getPaymentStatus(record);
              const meta = statusMeta[status];
              const alertRow = isDuePaymentAlertRow(record);
              return (
                <MobileDocumentCard
                  key={record.id}
                  title={record.supplier?.business_name}
                  number={record.invoice_number}
                  date={formatDisplayDate(record.date)}
                  address={record.supplier?.address}
                  statusLabel={meta?.label || status}
                  statusClassName={meta?.iconWrap || ""}
                  highlightClassName={alertRow ? "invoice-due-alert-row" : ""}
                  amounts={[
                    { label: "Gross", value: formatDecimal(record.grossAmount) },
                    {
                      label: "Paid",
                      value: formatDecimal(record.paidAmount),
                      className: "text-blue-600 dark:text-blue-400",
                    },
                    {
                      label: "Balance",
                      value: formatDecimal(record.balanceAmount),
                      className: "text-amber-600",
                    },
                    {
                      label: "Due",
                      value: record.dueDate
                        ? formatDisplayDate(record.dueDate)
                        : "—",
                    },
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
                              navigate(`/purchase-invoices/${record.id}/edit`)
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
                    <SortableHeader className="px-4 py-3" label="Invoice" sortKey="invoice" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <SortableHeader className="px-4 py-3" label="Date" sortKey="date" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <SortableHeader className="px-4 py-3" label="Due" sortKey="due" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <SortableHeader className="px-4 py-3" label="Supplier" sortKey="supplier" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <SortableHeader className="px-4 py-3" label="Warehouse" sortKey="warehouse" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <SortableHeader className="px-4 py-3" label="Gross" sortKey="gross" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <SortableHeader className="px-4 py-3" label="Received" sortKey="received" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <SortableHeader className="px-4 py-3" label="Balance" sortKey="balance" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <SortableHeader className="px-4 py-3" label="Status" sortKey="status" sortConfig={sortConfig} onSort={handleSort} />{" "}
                    <th className="px-4 py-3 text-right">Actions</th>{" "}
                  </tr>{" "}
                </thead>{" "}
                <tbody className="divide-y divide-slate-100 dark:divide-slate-700 bg-white dark:bg-slate-800">
                  {" "}
                  {records.map((record) => {
                    const status = getPaymentStatus(record);
                    const meta = statusMeta[status];
                    const alertRow = isDuePaymentAlertRow(record);
                    return (
                      <tr
                        key={record.id}
                        className={
                          alertRow ? "invoice-due-alert-row" : undefined
                        }
                      >
                        {" "}
                        <td className="px-4 py-3 font-semibold text-slate-900 dark:text-slate-100">
                          {" "}
                          {record.invoice_number}{" "}
                        </td>{" "}
                        <td className="px-4 py-3 text-slate-600 dark:text-slate-300">
                          {formatDisplayDate(record.date)}
                        </td>{" "}
                        <td className="px-4 py-3 text-slate-600 dark:text-slate-300">
                          {" "}
                          {record.dueDate
                            ? formatDisplayDate(record.dueDate)
                            : "—"}{" "}
                        </td>{" "}
                        <td className="px-4 py-3 text-slate-600 dark:text-slate-300">
                          {" "}
                          {record.supplier?.business_name}{" "}
                        </td>{" "}
                        <td className="px-4 py-3 text-slate-600 dark:text-slate-300">
                          {record.warehouse?.name}
                        </td>{" "}
                        <td className="px-4 py-3 text-right text-slate-600 dark:text-slate-300">
                          {formatDecimal(record.grossAmount)}
                        </td>
                        <td className="px-4 py-3 text-right font-semibold text-blue-600 dark:text-blue-400">
                          {formatDecimal(record.paidAmount)}
                        </td>
                        <td className="px-4 py-3 text-right font-semibold text-amber-600">
                          {formatDecimal(record.balanceAmount)}
                        </td>
                        <td className="px-4 py-3">
                          {" "}
                          <div className="flex flex-wrap items-center gap-2">
                            {" "}
                            <span
                              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-bold ${meta.iconWrap}`}
                            >
                              {" "}
                              {meta.Icon}{" "}
                              <span className={meta.rowClass}>
                                {meta.label}
                              </span>{" "}
                            </span>{" "}
                            <PaymentDetailsEye record={record} />{" "}
                          </div>{" "}
                        </td>{" "}
                        <td className="px-4 py-3 text-right">
                          {" "}
                          <div className="inline-flex flex-nowrap items-center justify-end gap-1 whitespace-nowrap">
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
                                    navigate(
                                      `/purchase-invoices/${record.id}/edit`,
                                    )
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
                        </td>{" "}
                      </tr>
                    );
                  })}{" "}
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
        title="Delete Purchase Invoice"
        description="This will remove the invoice and reverse its purchased quantities from the warehouse stock."
        onCancel={() => setDeleteId("")}
        onConfirm={confirmDelete}
      />{" "}
      {printModal ? (
        <PurchaseInvoicePrintModal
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
export default GetAllPurchaseInvoice;
