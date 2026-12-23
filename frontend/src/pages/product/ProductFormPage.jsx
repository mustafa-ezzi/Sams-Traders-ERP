import { z } from "zod";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import productService from "../../api/services/productService";
import rawMaterialService from "../../api/services/rawMaterialService";
import accountService from "../../api/services/accountService";
import unitService from "../../api/services/unitService";
import brandService from "../../api/services/brandService";
import { formatDecimal } from "../../utils/format";
import Card from "../../components/ui/Card";
import Button from "../../components/ui/Button";
import FormInput from "../../components/ui/FormInput";
import { useToast } from "../../context/ToastContext";
import { useAuth } from "../../context/AuthContext";
import DimensionCreateSelector from "../../components/ui/DimensionCreateSelector";
import SearchableSelect from "../../components/ui/SearchableSelect";
import {
  flattenAccountTree,
  formatAccountLabel,
  getPostableInventoryAccounts,
  getSelectablePostingAccounts,
  mergeAccountsById,
  uniqueAccountsByCode,
} from "../../utils/accounts";
import { parseApiError } from "../../utils/apiErrors";

const schema = z.object({
  name: z.string().trim().min(1, "Name is required"),
  sku: z.string().trim().optional(),
  productType: z.enum(["ASSEMBLY_PRODUCT", "FINISHED_GOOD"]),
  mouldingCharges: z.coerce.number().min(0),
  labourCharges: z.coerce.number().min(0),
  packagingCharges: z.coerce.number().min(0),
  directPrice: z.coerce.number().min(0),
  useCalculatedCost: z.boolean(),
  confirmedUnitCost: z.coerce.number().min(0),
  brand: z.union([z.string().uuid("Brand must be a valid UUID"), z.literal("")]),
  unit: z.union([z.string().uuid("Unit must be a valid UUID"), z.literal("")]),
  inventory_account: z.union([
    z.string().uuid("Inventory account must be a valid UUID"),
    z.literal(""),
  ]),
  cogs_account: z.union([
    z.string().uuid("COGS account must be a valid UUID"),
    z.literal(""),
  ]),
  revenue_account: z.union([
    z.string().uuid("Revenue account must be a valid UUID"),
    z.literal(""),
  ]),
});

const defaultValues = {
  name: "",
  sku: "",
  productType: "FINISHED_GOOD",
  mouldingCharges: 0,
  labourCharges: 0,
  packagingCharges: 0,
  directPrice: 0,
  useCalculatedCost: true,
  confirmedUnitCost: 0,
  brand: "",
  unit: "",
  inventory_account: "",
  cogs_account: "",
  revenue_account: "",
};

const selectClassName =
  "w-full rounded-2xl border border-slate-200 bg-white/90 px-4 py-3 text-sm text-slate-800 outline-none transition focus:border-blue-400 focus:ring-4 focus:ring-blue-100";

const getRawMaterialOptionLabel = (option) => {
  if (!option) return "";
  const parts = [
    option.name,
    option.brand_name || option.brand?.name,
    option.category_name || option.category?.name,
  ]
    .map((part) => String(part || "").trim())
    .filter(Boolean);
  return parts.join(" - ");
};

const getComponentProductOptionLabel = (option) => {
  if (!option) return "";
  const cost = option.net_amount ?? option.confirmed_unit_cost;
  return cost == null
    ? option.name
    : `${option.name} | Cost: ${formatDecimal(cost)}`;
};

const mergeOptionsById = (lists) => {
  const map = new Map();
  lists.flat().forEach((item) => {
    if (item?.id) map.set(String(item.id), item);
  });
  return [...map.values()];
};

const resolveComponentUnitId = (selected) => {
  if (!selected) return "";
  if (selected.unit) return selected.unit;
  const purchaseUnit = selected.purchase_unit;
  if (purchaseUnit && typeof purchaseUnit === "object") {
    return purchaseUnit.id || "";
  }
  return purchaseUnit || "";
};

const emptyMaterialRow = {
  component_type: "RAW_MATERIAL",
  raw_material_id: "",
  component_product_id: "",
  uom_id: "",
  quantity: 1,
  rate: 0,
};

const mapProductToForm = (product) => ({
  name: product.name,
  sku: product.sku || "",
  productType:
    product.product_type === "MANUFACTURED"
      ? "ASSEMBLY_PRODUCT"
      : product.product_type === "READY_MADE"
        ? "FINISHED_GOOD"
        : product.product_type,
  mouldingCharges: Number(product.moulding_charges || 0),
  labourCharges: Number(product.labour_charges || 0),
  packagingCharges: Number(product.packaging_cost || 0),
  directPrice: Number(product.direct_price || 0),
  useCalculatedCost: product.use_calculated_cost ?? true,
  confirmedUnitCost: Number(product.confirmed_unit_cost || 0),
  brand: product.brand || "",
  unit: product.unit || "",
  inventory_account: product.inventory_account || "",
  cogs_account: product.cogs_account || "",
  revenue_account: product.revenue_account || "",
});

const mapProductMaterials = (product) =>
  product.materials?.length
    ? product.materials.map((material) => ({
        component_type: material.component_type || "RAW_MATERIAL",
        raw_material_id: material.raw_material_id,
        component_product_id: material.component_product_id || "",
        uom_id: material.uom_id || "",
        quantity: Number(material.quantity),
        rate: Number(material.rate),
      }))
    : [
        emptyMaterialRow,
      ];

const FORM_ERROR_FIELDS = new Set([
  "name",
  "sku",
  "brand",
  "unit",
  "inventory_account",
  "cogs_account",
  "revenue_account",
  "direct_price",
  "confirmed_unit_cost",
  "product_type",
]);

const applyApiFieldErrors = (form, fieldErrors = {}) => {
  Object.entries(fieldErrors).forEach(([key, message]) => {
    if (!FORM_ERROR_FIELDS.has(key)) return;
    form.setError(key, { type: "server", message });
  });
};

const ProductFormPage = () => {
  const { id } = useParams();
  const isEditing = Boolean(id);
  const navigate = useNavigate();
  const location = useLocation();
  const toast = useToast();
  const { tenantId, allowedDimensions } = useAuth();
  const routeTenantId = location.state?.tenantId || "";
  const [createDimensionIds, setCreateDimensionIds] = useState(() =>
    tenantId ? [tenantId] : [],
  );
  const [productTenantId, setProductTenantId] = useState(routeTenantId);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [loadingSetupOptions, setLoadingSetupOptions] = useState(false);
  const [loadingAccountOptions, setLoadingAccountOptions] = useState(false);
  const [loadingComponentOptions, setLoadingComponentOptions] = useState(false);
  const [rawMaterialOptions, setRawMaterialOptions] = useState([]);
  const [brandOptions, setBrandOptions] = useState([]);
  const [unitOptions, setUnitOptions] = useState([]);
  const [inventoryAccounts, setInventoryAccounts] = useState([]);
  const [cogsAccounts, setCogsAccounts] = useState([]);
  const [revenueAccounts, setRevenueAccounts] = useState([]);
  const [componentProductOptions, setComponentProductOptions] = useState([]);
  const [materialRows, setMaterialRows] = useState([emptyMaterialRow]);

  const form = useForm({ resolver: zodResolver(schema), defaultValues });
  const productType = form.watch("productType");
  const useCalculatedCost = form.watch("useCalculatedCost");
  const componentTenantIds = useMemo(() => {
    if (isEditing) {
      return [productTenantId].filter(Boolean);
    }
    return [...new Set((createDimensionIds || []).filter(Boolean))];
  }, [createDimensionIds, isEditing, productTenantId]);
  const accountTenantId =
    componentTenantIds.length === 1 ? componentTenantIds[0] : "";

  const loadProductSetupOptions = useCallback(async (selectedTenantId = "") => {
    const [brandRes, unitRes] = await Promise.all([
      brandService.options(selectedTenantId),
      unitService.options(selectedTenantId),
    ]);

    setBrandOptions(brandRes || []);
    setUnitOptions(unitRes || []);
  }, []);

  const loadAccountOptions = useCallback(async (selectedTenantId) => {
    const dimensionCodes = [
      ...new Set(
        (allowedDimensions || [])
          .map((dimension) => dimension?.code)
          .filter(Boolean),
      ),
    ];
    if (!dimensionCodes.length && selectedTenantId) {
      dimensionCodes.push(selectedTenantId);
    }
    if (!dimensionCodes.length) {
      setInventoryAccounts([]);
      setCogsAccounts([]);
      setRevenueAccounts([]);
      return;
    }

    const accountTrees = await Promise.all(
      dimensionCodes.map((code) => accountService.list(undefined, code)),
    );
    const flatAccounts = mergeAccountsById(
      accountTrees.map((tree) => flattenAccountTree(tree || [])),
    );

    setInventoryAccounts(
      uniqueAccountsByCode(
        getPostableInventoryAccounts(flatAccounts),
        selectedTenantId || "",
      ),
    );
    setCogsAccounts(
      uniqueAccountsByCode(
        getSelectablePostingAccounts(flatAccounts, "COGS"),
        selectedTenantId || "",
      ),
    );
    setRevenueAccounts(
      uniqueAccountsByCode(
        getSelectablePostingAccounts(flatAccounts, "REVENUE"),
        selectedTenantId || "",
      ),
    );
  }, [allowedDimensions]);

  const loadComponentOptions = useCallback(
    async (tenantIds) => {
      const codes = [...new Set((tenantIds || []).filter(Boolean))];
      if (!codes.length) {
        setRawMaterialOptions([]);
        setComponentProductOptions([]);
        return;
      }

      const [rawMaterialRes, rawMaterialList, productOptionsRes] =
        await Promise.all([
          rawMaterialService.options(codes).catch(() => []),
          rawMaterialService.listAll(codes).catch(() => []),
          productService.options(codes).catch(() => []),
        ]);

      setRawMaterialOptions(
        mergeOptionsById([rawMaterialRes || [], rawMaterialList || []]),
      );
      setComponentProductOptions(
        (productOptionsRes || []).filter(
          (item) =>
            (item.product_type === "FINISHED_GOOD" ||
              item.product_type === "READY_MADE" ||
              item.product_type === "ASSEMBLY_PRODUCT" ||
              item.product_type === "MANUFACTURED") &&
            String(item.id) !== String(id),
        ),
      );
    },
    [id],
  );

  const refreshAccountOptions = useCallback(async () => {
    setLoadingAccountOptions(true);
    try {
      await loadAccountOptions(accountTenantId);
    } catch (refreshError) {
      toast.error(
        refreshError?.response?.data?.message ||
          "Failed to load account options",
      );
    } finally {
      setLoadingAccountOptions(false);
    }
  }, [accountTenantId, loadAccountOptions, toast]);

  const refreshComponentOptions = useCallback(async () => {
    setLoadingComponentOptions(true);
    try {
      await loadComponentOptions(componentTenantIds);
    } catch (loadError) {
      toast.error(
        loadError?.response?.data?.message ||
          "Failed to load component options for selected dimension",
      );
    } finally {
      setLoadingComponentOptions(false);
    }
  }, [componentTenantIds, loadComponentOptions, toast]);

  useEffect(() => {
    const loadSetup = async () => {
      setLoading(true);
      setLoadingSetupOptions(true);
      try {
        const product = isEditing
          ? await productService.getById(id, routeTenantId)
          : null;
        const selectedTenantId = product?.tenant_id || routeTenantId || "";

        if (selectedTenantId) {
          setProductTenantId(selectedTenantId);
        }

        await loadProductSetupOptions(selectedTenantId);

        if (product) {
          form.reset(mapProductToForm(product));
          setMaterialRows(mapProductMaterials(product));
        }
      } catch (loadError) {
        const parsed = parseApiError(loadError);
        toast.error(parsed.message || "Failed to load product form");
      } finally {
        setLoadingSetupOptions(false);
        setLoading(false);
      }
    };

    loadSetup();
  }, [form, id, isEditing, loadProductSetupOptions, routeTenantId, toast]);

  useEffect(() => {
    refreshComponentOptions();
  }, [refreshComponentOptions]);

  useEffect(() => {
    refreshAccountOptions();
  }, [refreshAccountOptions]);

  const refreshSelectOptionsProps = {};
  const refreshAccountOptionsProps = {};

  const selectedComponentKeys = materialRows
    .map((row) =>
      row.component_type === "RAW_MATERIAL"
        ? `RAW_MATERIAL:${row.raw_material_id}`
        : `${row.component_type}:${row.component_product_id}`,
    )
    .filter((key) => !key.endsWith(":"));
  const materialCost = materialRows.reduce(
    (sum, row) => sum + (Number(row.quantity) || 0) * (Number(row.rate) || 0),
    0,
  );
  const autoAssemblyCost =
    materialCost +
    (Number(form.watch("mouldingCharges")) || 0) +
    (Number(form.watch("labourCharges")) || 0) +
    (Number(form.watch("packagingCharges")) || 0);

  const onSubmit = form.handleSubmit(async (values) => {
    try {
      setSaving(true);
      const sanitizedRows = materialRows
        .filter((row) =>
          row.component_type === "RAW_MATERIAL"
            ? row.raw_material_id
            : row.component_product_id,
        )
        .map((row) => ({
          component_type: row.component_type,
          raw_material_id:
            row.component_type === "RAW_MATERIAL" ? row.raw_material_id : null,
          component_product_id:
            row.component_type !== "RAW_MATERIAL" ? row.component_product_id : null,
          uom_id: row.uom_id || null,
          quantity: Number(row.quantity),
          rate: Number(row.rate),
        }));

      if (
        values.productType === "ASSEMBLY_PRODUCT" &&
        sanitizedRows.length === 0
      ) {
        toast.error(
          "Assembly product must include at least one component line.",
        );
        return;
      }

      if (
        values.productType === "ASSEMBLY_PRODUCT" &&
        (isEditing ? !productTenantId : createDimensionIds.length !== 1)
      ) {
        toast.error(
          "Select one dimension for assembly products so component materials match the product dimension.",
        );
        return;
      }

      const payload = {
        name: values.name,
        sku: values.sku?.trim() || "",
        tenant_id: isEditing ? productTenantId : undefined,
        product_type: values.productType,
        moulding_charges: values.mouldingCharges,
        labour_charges: values.labourCharges,
        packaging_cost: values.packagingCharges,
        direct_price: values.directPrice,
        use_calculated_cost: values.useCalculatedCost,
        confirmed_unit_cost: values.confirmedUnitCost,
        brand: values.brand || null,
        unit: values.unit || null,
        inventory_account: values.inventory_account || null,
        cogs_account: values.cogs_account || null,
        revenue_account: values.revenue_account || null,
        materials:
          values.productType === "ASSEMBLY_PRODUCT" ? sanitizedRows : [],
      };

      if (isEditing) {
        if (!productTenantId) {
          toast.error("Select a dimension for this product.");
          return;
        }
        await productService.update(id, payload, productTenantId);
        toast.success("Product updated");
      } else {
        if (!createDimensionIds.length) {
          toast.error("Select at least one dimension to create this product in.");
          return;
        }
        const result = await productService.create(payload, createDimensionIds);
        toast.success(result?.message || "Product created");
      }
      navigate("/products");
    } catch (submitError) {
      const parsed = parseApiError(submitError);
      applyApiFieldErrors(form, parsed.fieldErrors);
      toast.error(parsed.message || "Save failed");
    } finally {
      setSaving(false);
    }
  });

  return (
    <section className="space-y-6">
      <Card className="bg-[linear-gradient(135deg,rgba(255,255,255,0.92),rgba(240,248,255,0.96))]">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-2xl font-extrabold tracking-tight text-slate-900 sm:text-3xl">
              {isEditing ? "Edit Product" : "Create Product"}
            </h2>
          </div>
          <Button
            type="button"
            variant="secondary"
            onClick={() => navigate("/products")}
          >
            Back to Products
          </Button>
        </div>
      </Card>

      <Card>
        {loading ? (
          <div className="py-10 text-center text-sm text-slate-500">
            Loading product form...
          </div>
        ) : (
          <form className="grid gap-4 xl:grid-cols-3" onSubmit={onSubmit}>
            <DimensionCreateSelector
              selectedIds={isEditing ? [productTenantId].filter(Boolean) : createDimensionIds}
              allowAll={!isEditing}
              label={isEditing ? "Dimension" : undefined}
              hint={
                isEditing
                  ? "This product is saved in the selected company. Assembly components must belong to the same dimension."
                  : "Every product must belong to a company. A separate copy is created in each selected dimension."
              }
              onChange={(nextIds) => {
                if (isEditing) {
                  const nextTenantId = nextIds[0] || "";
                  if (nextTenantId && nextTenantId !== productTenantId) {
                    setProductTenantId(nextTenantId);
                    setMaterialRows([emptyMaterialRow]);
                    form.setValue("inventory_account", "", {
                      shouldDirty: true,
                      shouldValidate: true,
                    });
                    form.setValue("cogs_account", "", {
                      shouldDirty: true,
                      shouldValidate: true,
                    });
                    form.setValue("revenue_account", "", {
                      shouldDirty: true,
                      shouldValidate: true,
                    });
                  }
                  return;
                }
                setCreateDimensionIds(nextIds);
                setMaterialRows([emptyMaterialRow]);
                form.setValue("inventory_account", "", {
                  shouldDirty: true,
                  shouldValidate: true,
                });
                form.setValue("cogs_account", "", {
                  shouldDirty: true,
                  shouldValidate: true,
                });
                form.setValue("revenue_account", "", {
                  shouldDirty: true,
                  shouldValidate: true,
                });
              }}
            />
            <FormInput
              label="Product Name"
              required
              placeholder="Enter product name"
              error={form.formState.errors.name?.message}
              {...form.register("name")}
            />
            <FormInput
              label="SKU Number"
              placeholder="Auto generated, for example AME - 0001"
              error={form.formState.errors.sku?.message}
              {...form.register("sku")}
            />

            <div className="space-y-2">
              <label className="block text-sm font-semibold text-slate-700">
                Product Type
              </label>
              <select
                className={selectClassName}
                {...form.register("productType")}
              >
                <option value="FINISHED_GOOD">Finished Good</option>
                <option value="ASSEMBLY_PRODUCT">Assembly Product</option>
              </select>
            </div>

            {productType === "FINISHED_GOOD" && (
              <FormInput
                label="Per Piece Price"
                required
                type="number"
                step="0.0001"
                error={form.formState.errors.directPrice?.message}
                {...form.register("directPrice")}
              />
            )}

            <div className="space-y-2">
              <label className="block text-sm font-semibold text-slate-700">
                Brand
              </label>
              <select
                className={selectClassName}
                {...form.register("brand")}
                {...refreshSelectOptionsProps}
                disabled={loadingSetupOptions}
              >
                <option value="">
                  {loadingSetupOptions ? "Loading brands..." : "Select brand"}
                </option>
                {brandOptions.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
              {form.formState.errors.brand?.message ? (
                <p className="text-sm text-rose-500">
                  {form.formState.errors.brand.message}
                </p>
              ) : null}
            </div>

            <div className="space-y-2">
              <label className="block text-sm font-semibold text-slate-700">
                Unit
              </label>
              <select
                className={selectClassName}
                {...form.register("unit")}
                {...refreshSelectOptionsProps}
                disabled={loadingSetupOptions}
              >
                <option value="">
                  {loadingSetupOptions ? "Loading units..." : "Select unit"}
                </option>
                {unitOptions.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
              {form.formState.errors.unit?.message ? (
                <p className="text-sm text-rose-500">
                  {form.formState.errors.unit.message}
                </p>
              ) : null}
            </div>

            <div className="space-y-2">
              <label className="block text-sm font-semibold text-slate-700">
                Inventory Account
              </label>
              <select
                className={selectClassName}
                {...form.register("inventory_account")}
                {...refreshAccountOptionsProps}
                disabled={loadingAccountOptions}
              >
                <option value="">
                  {loadingAccountOptions
                    ? "Loading inventory accounts..."
                    : "Select inventory account"}
                </option>
                {inventoryAccounts.map((item) => (
                  <option key={item.id} value={item.id}>
                    {formatAccountLabel(item)}
                  </option>
                ))}
              </select>
            </div>

            <div className="space-y-2">
              <label className="block text-sm font-semibold text-slate-700">
                COGS Account
              </label>
              <select
                className={selectClassName}
                {...form.register("cogs_account")}
                {...refreshAccountOptionsProps}
                disabled={loadingAccountOptions}
              >
                <option value="">
                  {loadingAccountOptions
                    ? "Loading COGS accounts..."
                    : "Select COGS account"}
                </option>
                {cogsAccounts.map((item) => (
                  <option key={item.id} value={item.id}>
                    {formatAccountLabel(item)}
                  </option>
                ))}
              </select>
            </div>

            <div className="space-y-2">
              <label className="block text-sm font-semibold text-slate-700">
                Revenue Account
              </label>
              <select
                className={selectClassName}
                {...form.register("revenue_account")}
                {...refreshAccountOptionsProps}
                disabled={loadingAccountOptions}
              >
                <option value="">
                  {loadingAccountOptions
                    ? "Loading revenue accounts..."
                    : "Select revenue account"}
                </option>
                {revenueAccounts.map((item) => (
                  <option key={item.id} value={item.id}>
                    {formatAccountLabel(item)}
                  </option>
                ))}
              </select>
            </div>

            <div className="rounded-[26px] border border-slate-200 bg-slate-50/80 p-4 xl:col-span-3">
              <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <p className="text-sm font-bold text-slate-800">
                    Material Lines
                  </p>
                  <p className="text-sm text-slate-500">
                    Server-side amount and net amount calculation stays intact.
                  </p>
                </div>
                {productType === "ASSEMBLY_PRODUCT" && (
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() =>
                      setMaterialRows((prev) => [
                        ...prev,
                        {
                          component_type: "RAW_MATERIAL",
                          raw_material_id: "",
                          component_product_id: "",
                          uom_id: "",
                          quantity: 1,
                          rate: 0,
                        },
                      ])
                    }
                  >
                    Add Line
                  </Button>
                )}
              </div>

              {productType === "FINISHED_GOOD" ? (
                <div className="rounded-2xl border border-dashed border-slate-300 bg-white/70 px-4 py-5 text-sm text-slate-500">
                  Finished goods do not require component lines.
                </div>
              ) : (
                <div className="space-y-3">
                  {materialRows.map((row, index) => {
                    const selectedMaterial = rawMaterialOptions.find(
                      (material) => material.id === row.raw_material_id,
                    );
                    const selectedComponentProduct = componentProductOptions.find(
                      (product) => product.id === row.component_product_id,
                    );
                    const selectedOption =
                      row.component_type === "RAW_MATERIAL"
                        ? selectedMaterial
                        : selectedComponentProduct;
                    const currentComponentKey =
                      row.component_type === "RAW_MATERIAL"
                        ? `RAW_MATERIAL:${row.raw_material_id}`
                        : `${row.component_type}:${row.component_product_id}`;
                    const componentProductLabel =
                      row.component_type === "ASSEMBLY_PRODUCT"
                        ? "Assembly Product"
                        : "Finished Good";
                    const rowOptions = (
                      row.component_type === "RAW_MATERIAL"
                        ? rawMaterialOptions
                        : componentProductOptions.filter((option) =>
                            row.component_type === "ASSEMBLY_PRODUCT"
                              ? option.product_type === "ASSEMBLY_PRODUCT" ||
                                option.product_type === "MANUFACTURED"
                              : option.product_type === "FINISHED_GOOD" ||
                                option.product_type === "READY_MADE",
                          )
                    ).filter((option) => {
                      const optionKey = `${row.component_type}:${option.id}`;
                      return (
                        optionKey === currentComponentKey ||
                        !selectedComponentKeys.includes(optionKey)
                      );
                    });
                    return (
                      <div
                        key={index}
                        className="grid gap-3 rounded-2xl border border-white bg-white p-4 shadow-sm md:grid-cols-[0.9fr_1.3fr_1fr_1fr_1fr_1fr_auto]"
                      >
                        <div className="space-y-2">
                          <label className="text-xs font-semibold text-slate-600">
                            Component Type
                          </label>
                          <select
                            className={selectClassName}
                            value={row.component_type}
                            onChange={(event) => {
                              const componentType = event.target.value;
                              setMaterialRows((prev) =>
                                prev.map((item, i) =>
                                  i === index
                                    ? {
                                        ...item,
                                        component_type: componentType,
                                        raw_material_id: "",
                                        component_product_id: "",
                                        uom_id: "",
                                        rate: 0,
                                      }
                                    : item,
                                ),
                              );
                            }}
                          >
                            <option value="RAW_MATERIAL">Raw Material</option>
                            <option value="FINISHED_GOOD">Finished Good</option>
                            <option value="ASSEMBLY_PRODUCT">Assembly Product</option>
                          </select>
                        </div>

                        <div className="space-y-2">
                          <label className="text-xs font-semibold text-slate-600">
                            {row.component_type === "RAW_MATERIAL"
                              ? "Raw Material"
                              : componentProductLabel}
                          </label>
                          <SearchableSelect
                            value={
                              row.component_type === "RAW_MATERIAL"
                                ? row.raw_material_id
                                : row.component_product_id
                            }
                            disabled={loadingComponentOptions}
                            options={rowOptions}
                            showAllOptions
                            getOptionLabel={
                              row.component_type === "RAW_MATERIAL"
                                ? getRawMaterialOptionLabel
                                : getComponentProductOptionLabel
                            }
                            placeholder={
                              loadingComponentOptions
                                ? "Loading options..."
                                : `Search ${
                                    row.component_type === "RAW_MATERIAL"
                                      ? "raw material"
                                      : componentProductLabel.toLowerCase()
                                  }`
                            }
                            onChange={(itemId, selected) => {
                              setMaterialRows((prev) =>
                                prev.map((item, i) =>
                                  i === index
                                    ? {
                                        ...item,
                                        raw_material_id:
                                          row.component_type === "RAW_MATERIAL"
                                            ? itemId
                                            : "",
                                        component_product_id:
                                          row.component_type !== "RAW_MATERIAL"
                                            ? itemId
                                            : "",
                                        uom_id:
                                          resolveComponentUnitId(selected) ||
                                          item.uom_id ||
                                          "",
                                        rate: selected
                                          ? Number(
                                              row.component_type ===
                                                "RAW_MATERIAL"
                                                ? selected.purchase_price
                                                : selected.net_amount,
                                            )
                                          : 0,
                                      }
                                    : item,
                                ),
                              );
                            }}
                          />
                        </div>

                        <div className="space-y-2">
                          <label className="text-xs font-semibold text-slate-600">
                            UOM
                          </label>
                          <select
                            className={selectClassName}
                            value={row.uom_id}
                            {...refreshSelectOptionsProps}
                            disabled={loadingSetupOptions}
                            onChange={(event) =>
                              setMaterialRows((prev) =>
                                prev.map((item, i) =>
                                  i === index
                                    ? { ...item, uom_id: event.target.value }
                                    : item,
                                ),
                              )
                            }
                          >
                            <option value="">
                              {loadingSetupOptions ? "Loading UOM..." : "Select UOM"}
                            </option>
                            {unitOptions.map((unit) => (
                              <option key={unit.id} value={unit.id}>
                                {unit.name}
                              </option>
                            ))}
                          </select>
                        </div>

                        <div className="space-y-2">
                          <label className="text-xs font-semibold text-slate-600">
                            Quantity (Units)
                          </label>
                          <input
                            type="number"
                            step="any"
                            min="0"
                            className={selectClassName}
                            placeholder="0.0000"
                            value={row.quantity}
                            onChange={(event) =>
                              setMaterialRows((prev) =>
                                prev.map((item, i) =>
                                  i === index
                                    ? {
                                        ...item,
                                        quantity: Number(
                                          event.target.value || 0,
                                        ),
                                      }
                                    : item,
                                ),
                              )
                            }
                          />
                        </div>

                        <div className="space-y-2">
                          <label className="text-xs font-semibold text-slate-600">
                            Rate
                          </label>
                          <input
                            type="number"
                            step="0.0001"
                            min="0"
                            className={selectClassName}
                            placeholder="0.00"
                            value={row.rate}
                            onChange={(event) =>
                              setMaterialRows((prev) =>
                                prev.map((item, i) =>
                                  i === index
                                    ? {
                                        ...item,
                                        rate: Number(event.target.value || 0),
                                      }
                                    : item,
                                ),
                              )
                            }
                          />
                          {selectedOption && (
                            <p className="text-xs text-slate-500">
                              {row.component_type !== "RAW_MATERIAL"
                                ? `${selectedComponentProduct.name} unit cost: ${formatDecimal(selectedComponentProduct.net_amount)}`
                                : `${getRawMaterialOptionLabel(selectedMaterial)} purchase price: ${selectedMaterial.purchase_price}`}
                            </p>
                          )}
                        </div>

                        <div className="space-y-2">
                          <label className="text-xs font-semibold text-slate-600">
                            Cost
                          </label>
                          <input
                            type="text"
                            readOnly
                            className="w-full cursor-not-allowed rounded-2xl border border-slate-200 bg-slate-100 px-4 py-3 text-sm text-slate-700 outline-none"
                            value={formatDecimal(
                              (Number(row.quantity) || 0) *
                                (Number(row.rate) || 0),
                            )}
                          />
                        </div>

                        <Button
                          type="button"
                          variant="danger"
                          className="h-fit md:mt-[34px]"
                          onClick={() =>
                            setMaterialRows((prev) =>
                              prev.length === 1
                                ? [
                                    {
                                      component_type: "RAW_MATERIAL",
                                      raw_material_id: "",
                                      component_product_id: "",
                                      uom_id: "",
                                      quantity: 1,
                                      rate: 0,
                                    },
                                  ]
                                : prev.filter((_, i) => i !== index),
                            )
                          }
                        >
                          Remove
                        </Button>
                      </div>
                    );
                  })}

                  <div className="mt-4 rounded-2xl border border-emerald-200 bg-emerald-50/70 p-4">
                    <div className="grid gap-4 lg:grid-cols-[1.2fr_1.2fr_1.2fr_1fr] lg:items-start">
                      <FormInput
                        label="Moulding Charges"
                        required
                        type="number"
                        step="0.0001"
                        error={form.formState.errors.mouldingCharges?.message}
                        {...form.register("mouldingCharges")}
                      />
                      <FormInput
                        label="Labour Charges"
                        required
                        type="number"
                        step="0.0001"
                        error={form.formState.errors.labourCharges?.message}
                        {...form.register("labourCharges")}
                      />
                      <FormInput
                        label="Packaging Charges"
                        required
                        type="number"
                        step="0.0001"
                        error={form.formState.errors.packagingCharges?.message}
                        {...form.register("packagingCharges")}
                      />
                      <div className="rounded-2xl border border-emerald-300 bg-white/90 px-4 py-3">
                        <label className="inline-flex items-center gap-2 text-sm font-semibold text-emerald-900">
                          <input
                            type="checkbox"
                            {...form.register("useCalculatedCost")}
                          />
                          Use calculated cost
                        </label>
                        <p className="mt-2 text-xs text-emerald-800">
                          Apply the BOM-based cost automatically for this
                          assembly product.
                        </p>
                      </div>
                    </div>

                    {!useCalculatedCost && (
                      <div className="mt-4 lg:max-w-sm">
                        <FormInput
                          label="Confirmed Unit Cost"
                          required
                          type="number"
                          step="0.0001"
                          error={
                            form.formState.errors.confirmedUnitCost?.message
                          }
                          {...form.register("confirmedUnitCost")}
                        />
                      </div>
                    )}

                    <div className="mt-4 flex flex-col gap-2 rounded-2xl border border-emerald-300 bg-white px-4 py-4 sm:flex-row sm:items-end sm:justify-between">
                      <div>
                        <p className="text-xs font-semibold uppercase tracking-wide text-emerald-700">
                          Final Calculated Amount
                        </p>
                        <p className="mt-1 text-2xl font-extrabold text-emerald-950">
                          {formatDecimal(autoAssemblyCost)}
                        </p>
                      </div>
                      <p className="max-w-md text-sm text-emerald-900">
                        This total combines component cost, moulding, labour,
                        and packaging for one unit.
                      </p>
                    </div>
                  </div>
                </div>
              )}
            </div>

            <div className="flex flex-col gap-3 sm:flex-row xl:col-span-3">
              <Button
                className="w-full sm:w-fit"
                type="submit"
                disabled={saving}
              >
                {saving ? "Saving..." : isEditing ? "Update" : "Create"}
              </Button>
              <Button
                type="button"
                variant="secondary"
                className="w-full sm:w-auto"
                onClick={() => navigate("/products")}
              >
                Cancel
              </Button>
            </div>
          </form>
        )}
      </Card>
    </section>
  );
};

export default ProductFormPage;
