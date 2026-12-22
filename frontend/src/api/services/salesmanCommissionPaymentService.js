import axiosInstance from "../axiosInstance";

const BASE_URL = "/sales/salesman-commission-payments/";

const mapPayment = (payment) => ({
  ...payment,
  salesmanId: payment.salesman?.id || payment.salesman_id || "",
  salesInvoiceId: payment.sales_invoice?.id || payment.sales_invoice_id || "",
  paymentAccountId: payment.payment_account?.id || payment.payment_account_id || "",
  payment: payment.payment ?? 0,
  paidAmount: payment.paid_amount ?? payment.paidAmount ?? 0,
  paidDate: payment.paid_date ?? payment.paidDate ?? "",
  isPaid: Boolean(payment.is_paid),
  invoice_count: payment.invoice_count ?? payment.lines?.length ?? 0,
  openingBalanceAmount:
    payment.opening_balance_amount ?? payment.openingBalanceAmount ?? 0,
  lines: payment.lines || [],
  commissionAmount: payment.commission_amount ?? payment.commissionAmount ?? 0,
  commissionPaidAmount:
    payment.commission_paid_amount ??
    payment.commissionPaidAmount ??
    payment.paid_amount ??
    0,
  commissionPendingAmount:
    payment.commission_pending_amount ?? payment.commissionPendingAmount ?? 0,
});

class SalesmanCommissionPaymentService {
  async list({ page = 1, limit = 20, search = "", ordering = "" }) {
    const response = await axiosInstance.get(BASE_URL, {
      params: { page, limit, search, ordering },
    });

    const items = response.data.data || response.data.results || [];
    return {
      data: items.map(mapPayment),
      total: response.data.total || 0,
      page: response.data.page || page,
      limit: response.data.limit || limit,
    };
  }

  async getById(id) {
    const response = await axiosInstance.get(`${BASE_URL}${id}/`);
    return mapPayment(response.data);
  }

  async create(payload) {
    const response = await axiosInstance.post(BASE_URL, payload);
    return {
      data: mapPayment(response.data.data || response.data),
      message:
        response.data.message ||
        "Salesman commission voucher created successfully",
    };
  }

  async update(id, payload) {
    const response = await axiosInstance.put(`${BASE_URL}${id}/`, payload);
    return {
      data: mapPayment(response.data.data || response.data),
      message:
        response.data.message ||
        "Salesman commission voucher updated successfully",
    };
  }

  async remove(id) {
    const response = await axiosInstance.delete(`${BASE_URL}${id}/`);
    return {
      data: null,
      message:
        response.data.message ||
        "Salesman commission voucher deleted successfully",
    };
  }

  async getInvoiceOptions(
    salesmanId,
    paymentId = "",
    { tenantId = "", fromDate = "", toDate = "" } = {},
  ) {
    if (!salesmanId) {
      return [];
    }

    const response = await axiosInstance.get(`${BASE_URL}invoice-options/`, {
      params: {
        salesman_id: salesmanId,
        payment_id: paymentId || "",
        ...(tenantId ? { tenant_id: tenantId } : {}),
        ...(fromDate ? { from_date: fromDate } : {}),
        ...(toDate ? { to_date: toDate } : {}),
      },
      headers: tenantId
        ? { "x-tenant-id": tenantId, "x-tenant-ids": tenantId }
        : {},
    });

    return response.data.data || [];
  }

  async getPendingCommissionOptions(
    salesmanId,
    paymentId = "",
    { tenantId = "", fromDate = "", toDate = "" } = {},
  ) {
    if (!salesmanId) {
      return {
        invoices: [],
        openingBalance: {
          commission_amount: "0.00",
          paid_amount: "0.00",
          pending_amount: "0.00",
          receipt_count: 0,
          lines: [],
        },
      };
    }

    const response = await axiosInstance.get(`${BASE_URL}invoice-options/`, {
      params: {
        salesman_id: salesmanId,
        payment_id: paymentId || "",
        ...(tenantId ? { tenant_id: tenantId } : {}),
        ...(fromDate ? { from_date: fromDate } : {}),
        ...(toDate ? { to_date: toDate } : {}),
      },
      headers: tenantId
        ? { "x-tenant-id": tenantId, "x-tenant-ids": tenantId }
        : {},
    });

    return {
      invoices: response.data.data || [],
      openingBalance: response.data.opening_balance || {
        commission_amount: "0.00",
        paid_amount: "0.00",
        pending_amount: "0.00",
        receipt_count: 0,
        lines: [],
      },
    };
  }

  async pay(id, payload) {
    const response = await axiosInstance.post(`${BASE_URL}${id}/pay/`, payload);
    return {
      data: mapPayment(response.data.data || response.data),
      message: response.data.message || "Commission voucher paid successfully",
    };
  }

  async generateFromReport(payload, tenantId = "") {
    const response = await axiosInstance.post(
      `${BASE_URL}generate-from-report/`,
      payload,
      {
        headers: tenantId
          ? { "x-tenant-id": tenantId, "x-tenant-ids": tenantId }
          : {},
      },
    );
    const items = response.data.data || [];
    return {
      data: items.map(mapPayment),
      skipped: response.data.skipped || [],
      message:
        response.data.message ||
        "Salesman commission vouchers generated successfully",
    };
  }
}

export default new SalesmanCommissionPaymentService();
