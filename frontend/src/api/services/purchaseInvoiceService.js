import axiosInstance from "../axiosInstance";

const BASE_URL = "/purchase/purchase-invoices/";

const mapInvoice = (invoice) => ({
  ...invoice,
  supplierId: invoice.supplier?.id || "",
  warehouseId: invoice.warehouse?.id || "",
  dueDate: invoice.due_date ?? invoice.dueDate ?? "",
  invoiceDiscount: invoice.invoice_discount ?? invoice.invoiceDiscount ?? 0,
  grossAmount: invoice.gross_amount ?? invoice.grossAmount ?? 0,
  netAmount: invoice.net_amount ?? invoice.netAmount ?? 0,
  returnedAmount: invoice.returned_amount ?? invoice.returnedAmount ?? 0,
  paidAmount: invoice.paid_amount ?? invoice.paidAmount ?? 0,
  balanceAmount: invoice.balance_amount ?? invoice.balanceAmount ?? 0,
  lines: (invoice.lines || []).map((line) => ({
    ...line,
    itemType: line.item_type || line.itemType || "FINISHED_GOOD",
    productId: line.product?.id || line.product_id || "",
    productName: line.product?.name || "",
    rawMaterialId: line.raw_material?.id || line.raw_material_id || "",
    rawMaterialName: line.raw_material?.name || "",
    uomName: line.uom_name || line.uomName || "",
    availableQuantity: line.available_quantity ?? line.availableQuantity ?? "0.00",
  })),
});

class PurchaseInvoiceService {
  async list({ page = 1, limit = 20, search = "", ordering = "" }) {
    const response = await axiosInstance.get(BASE_URL, {
      params: { page, limit, search, ordering },
    });

    const items = response.data.data || response.data.results || [];
    return {
      data: items.map(mapInvoice),
      total: response.data.total || 0,
      page: response.data.page || page,
      limit: response.data.limit || limit,
    };
  }

  async getById(id) {
    const response = await axiosInstance.get(`${BASE_URL}${id}/`);
    return mapInvoice(response.data);
  }

  async create(payload) {
    const response = await axiosInstance.post(BASE_URL, payload);
    return {
      data: mapInvoice(response.data.data || response.data),
      message: response.data.message || "Purchase invoice created successfully",
    };
  }

  async update(id, payload) {
    const response = await axiosInstance.put(`${BASE_URL}${id}/`, payload);
    return {
      data: mapInvoice(response.data.data || response.data),
      message: response.data.message || "Purchase invoice updated successfully",
    };
  }

  async remove(id) {
    const response = await axiosInstance.delete(`${BASE_URL}${id}/`);
    return {
      data: null,
      message: response.data.message || "Purchase invoice deleted successfully",
    };
  }

  async getAdvanceBalance(supplierId, invoiceId = "") {
    if (!supplierId) {
      return { available_amount: "0.0000", allocated_amount: "0.0000" };
    }
    const response = await axiosInstance.get(`${BASE_URL}advance-balance/`, {
      params: {
        supplier_id: supplierId,
        invoice_id: invoiceId || "",
      },
    });
    return (
      response.data.data || {
        available_amount: "0.0000",
        allocated_amount: "0.0000",
      }
    );
  }

  async getProductOptions(warehouseId, search = "") {
    const response = await axiosInstance.get(`${BASE_URL}product-options/`, {
      params: {
        warehouse_id: warehouseId || "",
        search,
      },
    });
    return response.data.data || [];
  }
}

export default new PurchaseInvoiceService();
