import axiosInstance from "../axiosInstance";

const BASE = "/auth/tenant-staff/";
const PRESET_BASE = "/auth/tenant-staff-access-presets/";

const tenantStaffService = {
  async list() {
    const response = await axiosInstance.get(BASE);
    return response.data;
  },
  async create(payload) {
    const response = await axiosInstance.post(BASE, payload);
    return response.data;
  },
  async update(id, payload) {
    const response = await axiosInstance.put(`${BASE}${id}/`, payload);
    return response.data;
  },
  async remove(id) {
    const response = await axiosInstance.delete(`${BASE}${id}/`);
    return response.data;
  },
  async listPresets() {
    const response = await axiosInstance.get(PRESET_BASE);
    return Array.isArray(response.data)
      ? response.data
      : response.data?.results || response.data?.data || [];
  },
  async createPreset(payload) {
    const response = await axiosInstance.post(PRESET_BASE, payload);
    return response.data;
  },
  async updatePreset(id, payload) {
    const response = await axiosInstance.put(`${PRESET_BASE}${id}/`, payload);
    return response.data;
  },
  async removePreset(id) {
    const response = await axiosInstance.delete(`${PRESET_BASE}${id}/`);
    return response.data;
  },
};

export default tenantStaffService;
