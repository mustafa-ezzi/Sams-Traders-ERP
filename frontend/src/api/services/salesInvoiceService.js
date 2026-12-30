import axiosInstance from "../axiosInstance";

const BASE_URL = "/sales/sales-invoices/";

const sumValues = (items, getter) =>
  items.reduce((sum, item) => sum + Number(getter(item) || 0), 0);

const mapInvoice = (invoice) => ({
  ...invoice,
  customerId: invoice.customer?.id || "",
  warehouseId: invoice.warehouse?.id || "",
  salesmanId: invoice.salesman?.id || "",
  salesmanCommissionRate:
    invoice.salesman_commission_rate ?? invoice.salesmanCommissionRate ?? 0,
  salesmanCommissionAmount:
    invoice.salesman_commission_amount ?? invoice.salesmanCommissionAmount ?? 0,
  dcNumber: invoice.dc_number ?? invoice.dcNumber ?? "",
  dueDate: invoice.due_date ?? invoice.dueDate ?? "",
  invoiceDiscount: invoice.invoice_discount ?? invoice.invoiceDiscount ?? 0,
  grossAmount: invoice.gross_amount ?? invoice.grossAmount ?? 0,
  netAmount: invoice.net_amount ?? invoice.netAmount ?? 0,
  returnedAmount: invoice.returned_amount ?? invoice.returnedAmount ?? 0,
  receivedAmount: invoice.received_amount ?? invoice.receivedAmount ?? 0,
  balanceAmount: invoice.balance_amount ?? invoice.balanceAmount ?? 0,
  salesOrderId: invoice.sales_order?.id || invoice.sales_order_id || "",
  orderReference:
    invoice.order_reference ??
    invoice.orderReference ??
    invoice.sales_order?.order_number ??
    "",
  salesOrder: invoice.sales_order
    ? {
        id: invoice.sales_order.id,
        orderNumber: invoice.sales_order.order_number,
        date: invoice.sales_order.date,
      }
    : null,
  lines: (invoice.lines || []).map((line) => {
    const mappedLine = {
      ...line,
      productId: line.product?.id || line.product_id || "",
      productName: line.product?.name || "",
      availableQuantity: line.available_quantity ?? line.availableQuantity ?? "0.00",
      costUsed: line.cost_used ?? line.costUsed ?? 0,
      costTotal: line.cost_total ?? line.costTotal ?? 0,
      profit: line.profit ?? 0,
    };
    return mappedLine;
  }),
});

const mapInvoiceWithTotals = (invoice) => {
  const mappedInvoice = mapInvoice(invoice);
  mappedInvoice.costTotal = sumValues(mappedInvoice.lines, (line) => line.costTotal);
  mappedInvoice.profit = sumValues(mappedInvoice.lines, (line) => line.profit);
  return mappedInvoice;
};

class SalesInvoiceService {
  async list({ page = 1, limit = 20, search = "", ordering = "" }) {
    const response = await axiosInstance.get(BASE_URL, {
      params: { page, limit, search, ordering },
    });

    const items = response.data.data || response.data.results || [];
    return {
      data: items.map(mapInvoiceWithTotals),
      total: response.data.total || 0,
      page: response.data.page || page,
      limit: response.data.limit || limit,
    };
  }

  async getById(id) {
    const response = await axiosInstance.get(`${BASE_URL}${id}/`);
    return mapInvoiceWithTotals(response.data);
  }

  async create(payload) {
    const response = await axiosInstance.post(BASE_URL, payload);
    return {
      data: mapInvoiceWithTotals(response.data.data || response.data),
      message: response.data.message || "Sales invoice created successfully",
    };
  }

  async update(id, payload) {
    const response = await axiosInstance.put(`${BASE_URL}${id}/`, payload);
    return {
      data: mapInvoiceWithTotals(response.data.data || response.data),
      message: response.data.message || "Sales invoice updated successfully",
    };
  }

  async remove(id) {
    const response = await axiosInstance.delete(`${BASE_URL}${id}/`);
    return {
      data: null,
      message: response.data.message || "Sales invoice deleted successfully",
    };
  }

  async getAdvanceBalance(customerId, invoiceId = "") {
    if (!customerId) {
      return { available_amount: "0.0000", allocated_amount: "0.0000" };
    }
    const response = await axiosInstance.get(`${BASE_URL}advance-balance/`, {
      params: {
        customer_id: customerId,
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

export default new SalesInvoiceService();
