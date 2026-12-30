import axiosInstance from "../axiosInstance";

class NotificationService {
  async list({ limit = 30 } = {}) {
    const response = await axiosInstance.get("/notifications/", {
      params: { limit },
    });
    return {
      data: response.data.data || [],
      unreadCount: response.data.unread_count || 0,
    };
  }

  async unreadCount() {
    const response = await axiosInstance.get("/notifications/unread-count/");
    return {
      unreadCount: response.data.unread_count || 0,
      latestId: response.data.latest_id || "",
      latestCreatedAt: response.data.latest_created_at || null,
    };
  }

  async markRead(id) {
    const response = await axiosInstance.post(`/notifications/${id}/read/`);
    return {
      unreadCount: response.data.unread_count || 0,
    };
  }

  async markAllRead() {
    const response = await axiosInstance.post("/notifications/read-all/");
    return {
      unreadCount: response.data.unread_count || 0,
    };
  }
}

export default new NotificationService();
