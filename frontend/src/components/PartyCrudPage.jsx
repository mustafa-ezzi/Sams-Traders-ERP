import { useEffect, useMemo, useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { Link, useNavigate, useParams } from "react-router-dom";
import StateView from "./StateView";
import Card from "./ui/Card";
import Button from "./ui/Button";
import FormInput from "./ui/FormInput";
import ConfirmModal from "./ui/ConfirmModal";
import IconButton from "./ui/IconButton";
import PageSizeSelect from "./ui/PageSizeSelect";
import SortableHeader from "./ui/SortableHeader";
import dimensionService from "../api/services/dimensionService";
import { useToast } from "../context/ToastContext";
import { useAuth } from "../context/AuthContext";
import partyOpeningBalanceService from "../api/services/partyOpeningBalanceService";
import accountService from "../api/services/accountService";
import PartyOpeningBalanceModal from "./parties/PartyOpeningBalanceModal";
import { formatAccountLabel } from "../utils/accounts";
import { formatMoney, formatDecimal } from "../utils/format";
import { buildListOrdering } from "../utils/listOrdering";
import { usePersistedListState } from "../hooks/usePersistedListState";
import {
  documentTypePath,
  ReportLink,
  sourceDocumentPath,
} from "../pages/reports/shared/reportLinks";

const schema = z.object({
  name: z.string().trim().min(1, "Name is required"),
  email: z.union([
    z.string().trim().email("Email must be valid"),
    z.literal(""),
  ]),
  phone_number: z.string().trim(),
  business_name: z.string().trim().min(1, "Business name is required"),
  address: z.string().trim().min(1, "Address is required"),
  account: z.union([
    z.string().uuid("Account must be a valid UUID"),
    z.literal(""),
  ]),
});

const defaultValues = {
  name: "",
  email: "",
  phone_number: "",
  business_name: "",
  address: "",
  account: "",
};

const selectClassName =
  "w-full rounded-2xl border border-slate-200 bg-white/90 px-4 py-3 text-sm text-slate-800 outline-none transition focus:border-blue-400 focus:ring-4 focus:ring-blue-100";

const partyOrderingFields = {
  name: "name",
  businessName: "business_name",
  email: "email",
  phone: "phone_number",
  account: "account__code",
  address: "address",
  balance: "current_balance",
};

const defaultPartySortConfig = { key: "businessName", direction: "asc" };

const resolvePartySortConfig = (sortConfig) =>
  sortConfig?.key ? sortConfig : defaultPartySortConfig;

const PartyCrudPage = ({
  title,
  service,
  partyType = "",
  view = "combined",
  basePath = "",
  accountLabel = "Control Account",
  accountOptions = [],
  loadingAccounts = false,
  autoControlAccount = false,
  controlAccountHint = "",
}) => {
  const navigate = useNavigate();
  const { id: routeId } = useParams();
  const isListView = view === "list";
  const isFormView = view === "form";
  const isCombinedView = !isListView && !isFormView;

  const listStorageKey = `party:${partyType || basePath || title}`;
  const {
    search,
    page,
    limit,
    sortConfig,
    setSearch,
    setPage,
    setLimit,
    setSortConfig,
  } = usePersistedListState(listStorageKey, {
    sortKey: "businessName",
    sortDir: "asc",
  });
  const activeSortConfig = resolvePartySortConfig(sortConfig);

  const [records, setRecords] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [inlineEditingId, setInlineEditingId] = useState("");
  const [total, setTotal] = useState(0);
  const [deleteId, setDeleteId] = useState("");
  const [openingBalances, setOpeningBalances] = useState([]);
  const [openingPartyOptions, setOpeningPartyOptions] = useState([]);
  const [openingDimensionOptions, setOpeningDimensionOptions] = useState([]);
  const [openingLoading, setOpeningLoading] = useState(false);
  const [openingPartyLoading, setOpeningPartyLoading] = useState(false);
  const [openingModalOpen, setOpeningModalOpen] = useState(false);
  const [editingOpening, setEditingOpening] = useState(null);
  const [deleteOpeningId, setDeleteOpeningId] = useState("");
  const [openingSearch, setOpeningSearch] = useState("");
  const [openingDimensionFilter, setOpeningDimensionFilter] = useState("");
  const [openingPage, setOpeningPage] = useState(1);
  const [openingTotal, setOpeningTotal] = useState(0);
  const [openingLimit, setOpeningLimit] = useState(10);
  const [openingSortConfig, setOpeningSortConfig] = useState({
    key: "date",
    direction: "desc",
  });
  const [loadingRecord, setLoadingRecord] = useState(false);
  const [selectedParty, setSelectedParty] = useState(null);
  const [partyLedger, setPartyLedger] = useState(null);
  const [ledgerLoading, setLedgerLoading] = useState(false);
  const [ledgerError, setLedgerError] = useState("");
  const toast = useToast();
  const { allowedDimensions, isTenantChild } = useAuth();

  const editingId = isFormView ? routeId || "" : inlineEditingId;
  const singularTitle = title.endsWith("s") ? title.slice(0, -1) : title;

  const form = useForm({
    resolver: zodResolver(schema),
    defaultValues,
  });

  const openingDimensions = useMemo(
    () => {
      if (openingDimensionOptions.length) {
        const activeFromApi = openingDimensionOptions
          .filter((item) => item?.is_active !== false)
          .map((item) => ({ code: item.code, name: item.name }));
        if (activeFromApi.length) return activeFromApi;
      }
      return (allowedDimensions || [])
        .filter((item) => item?.is_active)
        .map((item) => ({ code: item.code, name: item.name }));
    },
    [allowedDimensions, openingDimensionOptions],
  );

  const openingDimensionMap = useMemo(
    () => Object.fromEntries(openingDimensions.map((item) => [item.code, item.name])),
    [openingDimensions],
  );

  const openingPartyMap = useMemo(
    () =>
      Object.fromEntries(
        (openingPartyOptions || []).map((party) => [String(party.id), party]),
      ),
    [openingPartyOptions],
  );

  const loadRecords = async (
    nextPage = page,
    nextSearch = search,
    nextLimit = limit,
    nextSortConfig = sortConfig,
  ) => {
    setLoading(true);
    setError("");
    try {
      const response = await service.list({
        page: nextPage,
        limit: nextLimit,
        search: nextSearch,
        ordering: buildListOrdering(
          resolvePartySortConfig(nextSortConfig),
          partyOrderingFields,
          "business_name",
        ),
      });
      const nextRecords = response.data || [];
      setRecords(nextRecords);
      setTotal(response.total || 0);
      setPage(response.page || nextPage);
      setSelectedParty((current) => {
        if (!current) return current;
        return nextRecords.find((item) => item.id === current.id) || current;
      });
    } catch (loadError) {
      setError(
        loadError?.response?.data?.message ||
          `Failed to load ${title.toLowerCase()}`,
      );
    } finally {
      setLoading(false);
    }
  };

  const loadOpeningBalances = async (
    nextPage = openingPage,
    nextSearch = openingSearch,
    nextLimit = openingLimit,
    nextDimension = openingDimensionFilter,
    nextSortConfig = openingSortConfig,
  ) => {
    if (!partyType || isFormView) return;
    setOpeningLoading(true);
    try {
      const response = await partyOpeningBalanceService.list({
        page: nextPage,
        limit: nextLimit,
        search: nextSearch,
        partyType,
        tenantId: nextDimension,
        ordering: buildListOrdering(nextSortConfig, {
          party:
            partyType === "customer"
              ? "customer__business_name"
              : "supplier__business_name",
          dimension: "tenant_id",
          date: "date",
          amount: "amount",
          remarks: "remarks",
        }),
      });
      setOpeningBalances(response.data || []);
      setOpeningTotal(response.total || 0);
      setOpeningPage(response.page || nextPage);
    } catch {
      toast.error("Failed to load opening accounts");
    } finally {
      setOpeningLoading(false);
    }
  };

  const handleSort = (key) => {
    const currentSort = resolvePartySortConfig(sortConfig);
    const nextSortConfig = {
      key,
      direction:
        currentSort.key === key && currentSort.direction === "asc"
          ? "desc"
          : "asc",
    };
    setSortConfig(nextSortConfig);
    setPage(1);
    loadRecords(1, search, limit, nextSortConfig);
  };

  const handleOpeningSort = (key) => {
    const nextSortConfig = {
      key,
      direction:
        openingSortConfig.key === key &&
        openingSortConfig.direction === "asc"
          ? "desc"
          : "asc",
    };
    setOpeningSortConfig(nextSortConfig);
    setOpeningPage(1);
    loadOpeningBalances(
      1,
      openingSearch,
      openingLimit,
      openingDimensionFilter,
      nextSortConfig,
    );
  };

  useEffect(() => {
    if (!partyType || isFormView) return;
    let cancelled = false;
    dimensionService
      .list()
      .then((items) => {
        if (!cancelled) {
          setOpeningDimensionOptions(items || []);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setOpeningDimensionOptions([]);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [partyType, isFormView]);

  const loadOpeningPartyOptions = async () => {
    if (!partyType || isFormView) return;

    setOpeningPartyLoading(true);
    try {
      setOpeningPartyOptions((await service.options()) || []);
    } catch {
      toast.error(`Failed to load ${title.toLowerCase()} for opening accounts`);
      setOpeningPartyOptions([]);
    } finally {
      setOpeningPartyLoading(false);
    }
  };

  useEffect(() => {
    if (!isFormView) {
      loadRecords(page, search, limit, sortConfig);
      loadOpeningBalances(1, "", openingLimit, "");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- restore list state once per view
  }, [isFormView, partyType]);

  useEffect(() => {
    if (!isFormView && partyType) {
      loadOpeningPartyOptions();
    }
  }, [isFormView, partyType, openingDimensions.length]);

  useEffect(() => {
    if (!isFormView) return;

    if (!routeId) {
      form.reset(defaultValues);
      setLoadingRecord(false);
      return;
    }

    let cancelled = false;
    const load = async () => {
      setLoadingRecord(true);
      try {
        const response = await service.getById(routeId);
        const record = response.data || response;
        if (cancelled) return;
        form.reset({
          name: record.name || "",
          email: record.email || "",
          phone_number: record.phone_number || "",
          business_name: record.business_name || "",
          address: record.address || "",
          account: record.account || "",
        });
      } catch (editError) {
        if (!cancelled) {
          toast.error(
            editError?.response?.data?.message ||
              `Failed to load ${singularTitle.toLowerCase()}`,
          );
          navigate(basePath, { replace: true });
        }
      } finally {
        if (!cancelled) setLoadingRecord(false);
      }
    };

    load();
    return () => {
      cancelled = true;
    };
  }, [routeId, isFormView, basePath, service, form, navigate, singularTitle, toast]);

  const resetForm = () => {
    if (isFormView && basePath) {
      navigate(basePath);
      return;
    }
    setInlineEditingId("");
    form.reset(defaultValues);
  };

  const onSubmit = form.handleSubmit(async (values) => {
    try {
      const payload = {
        ...values,
        account: autoControlAccount ? null : values.account || null,
      };

      if (editingId) {
        await service.update(editingId, payload);
        toast.success(`${singularTitle} updated`);
      } else {
        await service.create(payload);
        toast.success(`${singularTitle} created`);
      }

      if (isFormView && basePath) {
        navigate(basePath);
        return;
      }

      resetForm();
      await loadRecords();
    } catch (submitError) {
      const responseData = submitError?.response?.data;
      const fieldMessage =
        responseData && typeof responseData === "object"
          ? Object.values(responseData)
              .flat()
              .find((value) => typeof value === "string")
          : "";
      const message =
        responseData?.detail ||
        responseData?.message ||
        fieldMessage ||
        "Save failed";
      setError(message);
      toast.error(message);
    }
  });

  const onEdit = async (recordId) => {
    if (isListView && basePath) {
      navigate(`${basePath}/${recordId}/edit`);
      return;
    }

    try {
      const response = await service.getById(recordId);
      const record = response.data || response;
      setInlineEditingId(record.id);
      form.reset({
        name: record.name || "",
        email: record.email || "",
        phone_number: record.phone_number || "",
        business_name: record.business_name || "",
        address: record.address || "",
        account: record.account || "",
      });
    } catch (editError) {
      const message =
        editError?.response?.data?.message ||
        `Failed to load ${singularTitle.toLowerCase()}`;
      setError(message);
      toast.error(message);
    }
  };

  const onDelete = async (recordId) => {
    try {
      await service.remove(recordId);
      toast.success(`${singularTitle} deleted`);
      if (selectedParty?.id === recordId) {
        setSelectedParty(null);
        setPartyLedger(null);
      }
      await loadRecords();
    } catch (deleteError) {
      const message = deleteError?.response?.data?.message || "Delete failed";
      setError(message);
      toast.error(message);
    }
  };

  const openPartyLedger = async (record) => {
    if (!partyType || !record?.id) return;
    setSelectedParty(record);
    setLedgerLoading(true);
    setLedgerError("");
    try {
      const response = await accountService.getPartyLedgerReport({
        partner_type: partyType,
        partner_id: record.id,
      });
      setPartyLedger(response);
    } catch (ledgerLoadError) {
      const message =
        ledgerLoadError?.response?.data?.message ||
        `Failed to load ${singularTitle.toLowerCase()} ledger`;
      setLedgerError(message);
      setPartyLedger(null);
      toast.error(message);
    } finally {
      setLedgerLoading(false);
    }
  };

  const partyDisplayName = (record) =>
    record?.business_name || record?.name || singularTitle;

  const totalPages = Math.max(1, Math.ceil(total / limit));
  const openingTotalPages = Math.max(1, Math.ceil(openingTotal / openingLimit));

  const handleSaveOpening = async (payload, openingId, dimensionCode = "") => {
    if (openingId) {
      const response = await partyOpeningBalanceService.update(openingId, {
        date: payload.date,
        amount: payload.amount,
        remarks: payload.remarks,
        party_type: payload.party_type,
      });
      toast.success(response.message || "Opening account updated");
    } else {
      const response = await partyOpeningBalanceService.create(payload, dimensionCode);
      toast.success(response.message || "Opening account saved");
    }
    await loadOpeningBalances();
    await loadRecords();
    if (selectedParty?.id) {
      await openPartyLedger(selectedParty);
    }
  };

  const handleDeleteOpening = async (openingId) => {
    try {
      const response = await partyOpeningBalanceService.remove(openingId);
      toast.success(response.message || "Opening account deleted");
      await loadOpeningBalances();
      await loadRecords();
      if (selectedParty?.id) {
        await openPartyLedger(selectedParty);
      }
    } catch (deleteError) {
      toast.error(
        deleteError?.response?.data?.message || "Failed to delete opening account",
      );
    }
  };

  const showForm = isFormView || isCombinedView;
  const showList = isListView || isCombinedView;

  const formCard = showForm ? (
    <Card>
      {isFormView ? (
        <div className="mb-4 flex items-center justify-between gap-3">
          <div>
            <h3 className="text-lg font-bold text-slate-900">
              {editingId ? `Edit ${singularTitle}` : `Create ${singularTitle}`}
            </h3>
          </div>
          <Button type="button" variant="secondary" onClick={resetForm}>
            Back to list
          </Button>
        </div>
      ) : null}

      {loadingRecord ? (
        <p className="text-sm text-slate-500">Loading...</p>
      ) : (
        <form className="grid gap-4 md:grid-cols-2" onSubmit={onSubmit}>
          <FormInput
            label="Name"
            required
            placeholder={`Enter ${singularTitle.toLowerCase()} name`}
            error={form.formState.errors.name?.message}
            {...form.register("name")}
          />
          <FormInput
            label="Business Name"
            required
            placeholder="Enter business name"
            error={form.formState.errors.business_name?.message}
            {...form.register("business_name")}
          />
          <FormInput
            label="Email"
            placeholder="Enter email"
            error={form.formState.errors.email?.message}
            {...form.register("email")}
          />
          <FormInput
            label="Phone Number"
            placeholder="Enter phone number (optional)"
            error={form.formState.errors.phone_number?.message}
            {...form.register("phone_number")}
          />
          {!autoControlAccount ? (
            <div className="space-y-2">
              <label className="block text-sm font-semibold text-slate-700">
                {accountLabel}
              </label>
              <select
                className={selectClassName}
                disabled={loadingAccounts}
                {...form.register("account")}
              >
                <option value="">Select account</option>
                {accountOptions.map((account) => (
                  <option key={account.id} value={account.id}>
                    {formatAccountLabel(account)}
                  </option>
                ))}
              </select>
              {form.formState.errors.account?.message && (
                <p className="text-sm text-rose-600">
                  {form.formState.errors.account.message}
                </p>
              )}
            </div>
          ) : (
            <div className="rounded-2xl border border-slate-200 bg-slate-50/80 px-4 py-3 text-sm text-slate-600 md:col-span-2">
              {controlAccountHint ||
                "The control account is assigned automatically for this dimension."}
            </div>
          )}
          <FormInput
            label="Address"
            required
            as="textarea"
            rows={3}
            className="min-h-[112px] resize-y"
            placeholder="Enter address"
            error={form.formState.errors.address?.message}
            {...form.register("address")}
          />
          <div className="flex flex-col gap-3 md:justify-end">
            <Button type="submit" className="w-full">
              {editingId ? "Update" : "Create"}
            </Button>
            {editingId && isCombinedView ? (
              <Button
                type="button"
                variant="secondary"
                className="w-full"
                onClick={resetForm}
              >
                Cancel
              </Button>
            ) : null}
          </div>
        </form>
      )}
    </Card>
  ) : null;

  return (
    <section className="space-y-6">
      {partyType && !isFormView ? (
        <PartyOpeningBalanceModal
          open={openingModalOpen}
          onClose={() => {
            setOpeningModalOpen(false);
            setEditingOpening(null);
          }}
          partyType={partyType}
          partyLabel={singularTitle}
          partyOptions={openingPartyOptions}
          dimensions={openingDimensions}
          loadingParties={openingPartyLoading}
          dimensionMap={openingDimensionMap}
          editingRecord={editingOpening}
          onSubmit={handleSaveOpening}
        />
      ) : null}

      <ConfirmModal
        open={Boolean(deleteOpeningId)}
        title="Delete Opening Account"
        description="This removes the opening balance and reverses its journal entry."
        onCancel={() => setDeleteOpeningId("")}
        onConfirm={async () => {
          const selectedId = deleteOpeningId;
          setDeleteOpeningId("");
          await handleDeleteOpening(selectedId);
        }}
      />

      <ConfirmModal
        open={Boolean(deleteId)}
        title={`Delete ${singularTitle}`}
        description="This action will soft delete the record. Continue?"
        onCancel={() => setDeleteId("")}
        onConfirm={async () => {
          const selectedId = deleteId;
          setDeleteId("");
          await onDelete(selectedId);
        }}
      />

      {showList ? (
        <>
          <Card className="bg-[linear-gradient(135deg,rgba(255,255,255,0.92),rgba(224,242,254,0.96))]">
            <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
              <div>
                <h2 className="mt-2 text-2xl font-extrabold tracking-tight text-slate-900 sm:text-3xl">
                  {title}
                </h2>
                {isTenantChild ? (
                  <p className="mt-1 text-sm text-slate-500">
                    You can see the {title.toLowerCase()} you created.
                  </p>
                ) : null}
              </div>
              <div className="flex w-full flex-col gap-2 sm:flex-row lg:w-auto">
                <input
                  className="w-full rounded-2xl border border-slate-200 bg-white px-4 py-3 text-sm outline-none transition placeholder:text-slate-400 focus:border-blue-400 focus:ring-4 focus:ring-blue-100 sm:w-72"
                  placeholder={`Search ${title.toLowerCase()}`}
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      event.preventDefault();
                      loadRecords(1, search);
                    }
                  }}
                />
                <Button variant="secondary" onClick={() => loadRecords(1, search)}>
                  Search
                </Button>
                {isListView && basePath ? (
                  <Link to={`${basePath}/create`}>
                    <Button type="button">Create {singularTitle}</Button>
                  </Link>
                ) : null}
                {partyType ? (
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() => {
                      setEditingOpening(null);
                      setOpeningModalOpen(true);
                      if (!openingPartyOptions.length && !openingPartyLoading) {
                        loadOpeningPartyOptions();
                      }
                    }}
                  >
                    Opening Account
                  </Button>
                ) : null}
              </div>
            </div>
          </Card>

          <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(280px,0.42fr)_minmax(0,1fr)]">
            <StateView
              loading={loading}
              error={error}
              isEmpty={!loading && !error && records.length === 0}
              emptyMessage={`No ${title.toLowerCase()} found`}
            >
              <Card className="overflow-hidden p-0">
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead className="bg-[linear-gradient(180deg,#edf4ff,#e1ebff)] text-left">
                      <tr>
                        <SortableHeader
                          className="px-5 py-4 font-bold text-slate-700"
                          label={singularTitle}
                          sortKey="businessName"
                          sortConfig={activeSortConfig}
                          onSort={handleSort}
                        />
                        <SortableHeader
                          className="px-5 py-4 text-right font-bold text-slate-700"
                          label="Balance"
                          sortKey="balance"
                          sortConfig={activeSortConfig}
                          onSort={handleSort}
                        />
                        <th className="px-5 py-4 text-right font-bold text-slate-700">
                          Actions
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {records.map((record) => {
                        const isSelected = selectedParty?.id === record.id;
                        return (
                          <tr
                            key={record.id}
                            className={`border-t border-slate-100 transition ${
                              isSelected
                                ? "bg-blue-50"
                                : "bg-white/80 hover:bg-blue-50/50"
                            }`}
                          >
                            <td className="px-5 py-4">
                              <button
                                type="button"
                                className="text-left font-semibold text-blue-700 hover:underline"
                                onClick={() => openPartyLedger(record)}
                              >
                                {partyDisplayName(record)}
                              </button>
                            </td>
                            <td className="px-5 py-4 text-right font-semibold tabular-nums text-slate-900">
                              {formatMoney(record.current_balance)}
                            </td>
                            <td className="px-5 py-4 text-right">
                              <div className="flex justify-end gap-2">
                                <IconButton
                                  icon="edit"
                                  label={`Edit ${singularTitle}`}
                                  onClick={() => onEdit(record.id)}
                                />
                                <IconButton
                                  icon="delete"
                                  label={`Delete ${singularTitle}`}
                                  onClick={() => setDeleteId(record.id)}
                                />
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>

                <div className="flex flex-col gap-3 border-t border-slate-100 px-5 py-4 text-sm text-slate-500 sm:flex-row sm:items-center sm:justify-between">
                  <span className="text-center sm:text-left">
                    {total} total records
                  </span>
                  <div className="flex flex-wrap items-center justify-center gap-2 sm:justify-end">
                    <PageSizeSelect
                      value={limit}
                      onChange={(nextLimit) => {
                        setLimit(nextLimit);
                        loadRecords(1, search, nextLimit);
                      }}
                      disabled={loading}
                    />
                    <Button
                      variant="secondary"
                      type="button"
                      disabled={page <= 1}
                      onClick={() => loadRecords(page - 1, search)}
                    >
                      Prev
                    </Button>
                    <span className="font-semibold text-slate-700">
                      Page {page} / {totalPages}
                    </span>
                    <Button
                      variant="secondary"
                      type="button"
                      disabled={page >= totalPages}
                      onClick={() => loadRecords(page + 1, search)}
                    >
                      Next
                    </Button>
                  </div>
                </div>
              </Card>
            </StateView>

            <Card className="space-y-4">
              {selectedParty ? (
                <>
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between">
                    <div>
                      <h3 className="text-lg font-bold text-slate-900">
                        {partyDisplayName(selectedParty)} ledger
                      </h3>
                      <p className="mt-1 text-sm text-slate-500">
                        Invoices, returns, payments, and the running balance for
                        this {singularTitle.toLowerCase()}.
                      </p>
                    </div>
                    <p className="text-lg font-extrabold tabular-nums text-slate-900">
                      {formatMoney(
                        partyLedger?.summary?.grand_total ??
                          selectedParty.current_balance,
                      )}
                    </p>
                  </div>
                  {ledgerLoading ? (
                    <p className="text-sm text-slate-500">Loading ledger…</p>
                  ) : ledgerError ? (
                    <p className="text-sm text-rose-600">{ledgerError}</p>
                  ) : (partyLedger?.rows || []).length ? (
                    <div className="overflow-x-auto rounded-2xl border border-slate-200">
                      <table className="min-w-full text-sm">
                        <thead className="bg-slate-50 text-left text-xs font-bold uppercase tracking-[0.12em] text-slate-500">
                          <tr>
                            <th className="px-4 py-3">Document</th>
                            <th className="px-4 py-3">Type</th>
                            <th className="px-4 py-3">Date</th>
                            <th className="px-4 py-3">Remarks</th>
                            <th className="px-4 py-3 text-right">Debit</th>
                            <th className="px-4 py-3 text-right">Credit</th>
                            <th className="px-4 py-3 text-right">Balance</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(partyLedger.rows || []).map((row, index) => (
                            <tr
                              key={`${row.id}-${row.date}-${index}`}
                              className="border-t border-slate-100"
                            >
                              <td className="px-4 py-3 font-semibold text-blue-700">
                                <ReportLink
                                  to={
                                    sourceDocumentPath(
                                      row.source_type,
                                      row.source_id,
                                    ) ||
                                    documentTypePath(
                                      row.document_type,
                                      row.source_id,
                                    )
                                  }
                                  title="Open document"
                                >
                                  {row.id}
                                </ReportLink>
                              </td>
                              <td className="px-4 py-3 text-slate-600">
                                {row.document_type}
                              </td>
                              <td className="px-4 py-3 text-slate-600">
                                {row.date}
                              </td>
                              <td className="px-4 py-3 text-slate-600">
                                {row.remarks || "-"}
                              </td>
                              <td className="px-4 py-3 text-right font-semibold text-rose-700">
                                {formatDecimal(row.debit)}
                              </td>
                              <td className="px-4 py-3 text-right font-semibold text-emerald-700">
                                {formatDecimal(row.credit)}
                              </td>
                              <td className="px-4 py-3 text-right font-bold text-slate-900">
                                {formatDecimal(row.balance)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <p className="text-sm text-slate-500">
                      No ledger activity found for this {singularTitle.toLowerCase()}.
                    </p>
                  )}
                </>
              ) : (
                <div className="py-10 text-center">
                  <h3 className="text-lg font-bold text-slate-900">
                    {singularTitle} ledger
                  </h3>
                  <p className="mt-2 text-sm text-slate-500">
                    Click a {singularTitle.toLowerCase()} name to view its
                    ledger beside this list.
                  </p>
                </div>
              )}
            </Card>
          </div>

          {partyType ? (
            <Card className="space-y-4">
              <div className="flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
                <div>
                  <h3 className="text-lg font-bold text-slate-900">Opening Accounts</h3>
                  <p className="text-sm text-slate-500">
                    Posted to receivable/payable control accounts for party ledger reports.
                  </p>
                </div>
                <div className="flex w-full flex-col gap-2 sm:flex-row sm:flex-wrap lg:w-auto lg:justify-end">
                  <input
                    className="w-full rounded-2xl border border-slate-200 bg-white px-4 py-3 text-sm outline-none transition placeholder:text-slate-400 focus:border-blue-400 focus:ring-4 focus:ring-blue-100 sm:w-56"
                    placeholder={`Search ${singularTitle.toLowerCase()}, remarks…`}
                    value={openingSearch}
                    onChange={(event) => setOpeningSearch(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") {
                        event.preventDefault();
                        loadOpeningBalances(1, openingSearch, openingLimit, openingDimensionFilter);
                      }
                    }}
                  />
                  <select
                    className="w-full rounded-2xl border border-slate-200 bg-white px-4 py-3 text-sm text-slate-800 outline-none transition focus:border-blue-400 focus:ring-4 focus:ring-blue-100 sm:w-48"
                    value={openingDimensionFilter}
                    onChange={(event) => {
                      const nextDimension = event.target.value;
                      setOpeningDimensionFilter(nextDimension);
                      loadOpeningBalances(1, openingSearch, openingLimit, nextDimension);
                    }}
                  >
                    <option value="">All dimensions</option>
                    {openingDimensions.map((dimension) => (
                      <option key={dimension.code} value={dimension.code}>
                        {dimension.name}
                      </option>
                    ))}
                  </select>
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() =>
                      loadOpeningBalances(1, openingSearch, openingLimit, openingDimensionFilter)
                    }
                  >
                    Search
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() => {
                      setEditingOpening(null);
                      setOpeningModalOpen(true);
                      if (!openingPartyOptions.length && !openingPartyLoading) {
                        loadOpeningPartyOptions();
                      }
                    }}
                  >
                    Add Opening Account
                  </Button>
                </div>
              </div>

              <div className="overflow-x-auto rounded-2xl border border-slate-200">
                <table className="w-full min-w-[760px] text-sm">
                  <thead className="bg-slate-50 text-left">
                    <tr>
                      {[
                        [singularTitle, "party"],
                        ["Dimension", "dimension"],
                        ["Date", "date"],
                        ["Amount", "amount"],
                        ["Remarks", "remarks"],
                      ].map(([label, key]) => (
                        <SortableHeader
                          key={key}
                          className={`px-4 py-3 font-bold text-slate-700 ${
                            key === "amount" ? "text-right" : ""
                          }`}
                          label={label}
                          sortKey={key}
                          sortConfig={openingSortConfig}
                          onSort={handleOpeningSort}
                        />
                      ))}
                      <th className="px-4 py-3 text-right font-bold text-slate-700">Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {openingLoading ? (
                      <tr>
                        <td colSpan={6} className="px-4 py-6 text-center text-slate-500">
                          Loading opening accounts...
                        </td>
                      </tr>
                    ) : openingBalances.length === 0 ? (
                      <tr>
                        <td colSpan={6} className="px-4 py-6 text-center text-slate-500">
                          No opening accounts found.
                        </td>
                      </tr>
                    ) : (
                      openingBalances.map((record) => (
                        <tr key={record.id} className="border-t border-slate-100">
                          <td className="px-4 py-3 font-medium text-slate-800">
                            {record.partyName}
                          </td>
                          <td className="px-4 py-3 text-slate-600">
                            {openingDimensionMap[record.tenant_id || record.tenantId] ||
                              openingPartyMap[
                                String(record.customerId || record.supplierId || "")
                              ]?.dimension_name ||
                              "—"}
                          </td>
                          <td className="px-4 py-3 text-slate-600">{record.date}</td>
                          <td className="px-4 py-3 text-right font-semibold tabular-nums text-slate-900">
                            {formatMoney(record.amount)}
                          </td>
                          <td className="px-4 py-3 text-slate-600">
                            {record.remarks || "—"}
                          </td>
                          <td className="px-4 py-3 text-right">
                            <div className="flex justify-end gap-2">
                              <IconButton
                                icon="edit"
                                label="Edit opening account"
                                onClick={() => {
                                  setEditingOpening(record);
                                  setOpeningModalOpen(true);
                                }}
                              />
                              <IconButton
                                icon="delete"
                                label="Delete opening account"
                                onClick={() => setDeleteOpeningId(record.id)}
                              />
                            </div>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>

              <div className="flex flex-col gap-3 text-sm text-slate-500 sm:flex-row sm:items-center sm:justify-between">
                <span className="text-center sm:text-left">
                  {openingTotal} total opening accounts
                </span>
                <div className="flex flex-wrap items-center justify-center gap-2 sm:justify-end">
                  <PageSizeSelect
                    value={openingLimit}
                    onChange={(nextLimit) => {
                      setOpeningLimit(nextLimit);
                      loadOpeningBalances(1, openingSearch, nextLimit, openingDimensionFilter);
                    }}
                    disabled={openingLoading}
                  />
                  <Button
                    variant="secondary"
                    type="button"
                    disabled={openingPage <= 1 || openingLoading}
                    onClick={() =>
                      loadOpeningBalances(
                        openingPage - 1,
                        openingSearch,
                        openingLimit,
                        openingDimensionFilter,
                      )
                    }
                  >
                    Prev
                  </Button>
                  <span className="font-semibold text-slate-700">
                    Page {openingPage} / {openingTotalPages}
                  </span>
                  <Button
                    variant="secondary"
                    type="button"
                    disabled={openingPage >= openingTotalPages || openingLoading}
                    onClick={() =>
                      loadOpeningBalances(
                        openingPage + 1,
                        openingSearch,
                        openingLimit,
                        openingDimensionFilter,
                      )
                    }
                  >
                    Next
                  </Button>
                </div>
              </div>
            </Card>
          ) : null}
        </>
      ) : null}

      {isCombinedView ? formCard : null}
      {isFormView ? formCard : null}
    </section>
  );
};

export default PartyCrudPage;
