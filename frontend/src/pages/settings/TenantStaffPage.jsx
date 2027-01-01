import { useEffect, useMemo, useState } from "react";
import Card from "../../components/ui/Card";
import Button from "../../components/ui/Button";
import FormInput from "../../components/ui/FormInput";
import StateView from "../../components/StateView";
import IconButton from "../../components/ui/IconButton";
import ConfirmModal from "../../components/ui/ConfirmModal";
import { useToast } from "../../context/ToastContext";
import tenantStaffService from "../../api/services/tenantStaffService";
import salesmanService from "../../api/services/salesmanService";
import {
  TENANT_UI_PERMISSION_GROUPS,
  getModuleAccessMode,
  setModuleAccessMode,
} from "../../constants/tenantUiPermissions";
import {
  isPartnerRole,
  normalizeStaffRoleValue,
  staffRoleOptions,
} from "../../constants/staffRoles";

const emptyForm = {
  username: "",
  email: "",
  password: "",
  tenant_role: "",
  ui_permissions: [],
  data_access: {
    salesman_ids: [],
  },
};

const accessSelectClassName =
  "rounded-lg border border-slate-200 bg-white px-2 py-1 text-sm dark:border-slate-600 dark:bg-slate-800";

const TenantStaffPage = () => {
  const toast = useToast();
  const [rows, setRows] = useState([]);
  const [salesmen, setSalesmen] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [form, setForm] = useState(emptyForm);
  const [editingId, setEditingId] = useState("");
  const [saving, setSaving] = useState(false);
  const [deleteId, setDeleteId] = useState("");
  const [search, setSearch] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [presets, setPresets] = useState([]);
  const [presetName, setPresetName] = useState("");
  const [selectedPresetId, setSelectedPresetId] = useState("");
  const [savingPreset, setSavingPreset] = useState(false);
  const [deletePresetId, setDeletePresetId] = useState("");

  const filteredRows = useMemo(() => {
    const term = appliedSearch.trim().toLowerCase();
    if (!term) return rows;
    return rows.filter((row) =>
      [row.username, row.email, row.tenant_role].some((value) =>
        String(value || "")
          .toLowerCase()
          .includes(term),
      ),
    );
  }, [appliedSearch, rows]);

  const loadPresets = async () => {
    try {
      const data = await tenantStaffService.listPresets();
      setPresets(Array.isArray(data) ? data : []);
    } catch {
      setPresets([]);
    }
  };

  const load = async () => {
    setLoading(true);
    setError("");
    try {
      const data = await tenantStaffService.list();
      setRows(Array.isArray(data) ? data : data?.results || []);
      await loadPresets();
    } catch (e) {
      setError(e?.response?.data?.detail || "Failed to load staff users");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  useEffect(() => {
    salesmanService
      .options()
      .then(setSalesmen)
      .catch(() => setSalesmen([]));
  }, []);

  const togglePerm = (key) => {
    setForm((prev) => {
      const set = new Set(prev.ui_permissions);
      if (set.has(key)) set.delete(key);
      else set.add(key);
      return { ...prev, ui_permissions: [...set] };
    });
  };

  const setAccessMode = (writeKey, mode) => {
    setForm((prev) => ({
      ...prev,
      ui_permissions: setModuleAccessMode(prev.ui_permissions, writeKey, mode),
    }));
  };

  const toggleSalesmanAccess = (salesmanId) => {
    setForm((prev) => {
      const set = new Set(prev.data_access?.salesman_ids || []);
      if (set.has(salesmanId)) set.delete(salesmanId);
      else set.add(salesmanId);
      return {
        ...prev,
        data_access: {
          ...prev.data_access,
          salesman_ids: [...set],
        },
      };
    });
  };

  const reset = () => {
    setForm(emptyForm);
    setEditingId("");
    setSelectedPresetId("");
  };

  const applyPreset = (presetId) => {
    setSelectedPresetId(presetId);
    const preset = presets.find((row) => String(row.id) === String(presetId));
    if (!preset) return;
    setForm((prev) => ({
      ...prev,
      ui_permissions: Array.isArray(preset.ui_permissions)
        ? [...preset.ui_permissions]
        : [],
      data_access: {
        salesman_ids: Array.isArray(preset.data_access?.salesman_ids)
          ? [...preset.data_access.salesman_ids]
          : [],
      },
    }));
    toast.success(`Applied predefined access “${preset.name}”`);
  };

  const savePreset = async () => {
    const name = presetName.trim();
    if (!name) {
      toast.error("Enter a name for this predefined access.");
      return;
    }
    if (!form.ui_permissions.length) {
      toast.error("Select at least one module permission before saving.");
      return;
    }
    setSavingPreset(true);
    try {
      const payload = {
        name,
        ui_permissions: form.ui_permissions,
        data_access: {
          salesman_ids: form.data_access?.salesman_ids || [],
        },
      };
      const existing = presets.find(
        (row) => row.name.toLowerCase() === name.toLowerCase(),
      );
      if (existing) {
        await tenantStaffService.updatePreset(existing.id, payload);
        toast.success("Predefined access updated");
      } else {
        await tenantStaffService.createPreset(payload);
        toast.success("Predefined access saved");
      }
      setPresetName("");
      await loadPresets();
    } catch (e) {
      const msg =
        e?.response?.data?.name?.[0] ||
        e?.response?.data?.message ||
        e?.response?.data?.detail ||
        "Failed to save predefined access";
      toast.error(msg);
    } finally {
      setSavingPreset(false);
    }
  };

  const onDeletePreset = async () => {
    if (!deletePresetId) return;
    try {
      await tenantStaffService.removePreset(deletePresetId);
      toast.success("Predefined access removed");
      if (selectedPresetId === deletePresetId) setSelectedPresetId("");
      setDeletePresetId("");
      await loadPresets();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Failed to remove predefined access");
    }
  };

  const onSubmit = async (event) => {
    event.preventDefault();
    if (!form.ui_permissions.length) {
      toast.error("Select at least one module permission.");
      return;
    }
    setSaving(true);
    try {
      const payload = {
        username: form.username.trim(),
        email: form.email.trim(),
        tenant_role: form.tenant_role.trim(),
        ui_permissions: form.ui_permissions,
        data_access: {
          salesman_ids: form.data_access?.salesman_ids || [],
        },
      };
      if (form.password?.trim()) {
        payload.password = form.password;
      }
      if (editingId) {
        await tenantStaffService.update(editingId, payload);
        toast.success("Staff user updated");
      } else {
        if (!form.password?.trim()) {
          toast.error("Password is required for new users");
          setSaving(false);
          return;
        }
        await tenantStaffService.create({
          ...payload,
          password: form.password,
        });
        toast.success("Staff user created");
      }
      reset();
      await load();
    } catch (e) {
      const msg =
        e?.response?.data?.message ||
        e?.response?.data?.detail ||
        Object.values(e?.response?.data || {})?.[0]?.[0] ||
        "Save failed";
      toast.error(msg);
    } finally {
      setSaving(false);
    }
  };

  const onEdit = (row) => {
    setEditingId(row.id);
    setForm({
      username: row.username || "",
      email: row.email || "",
      password: "",
      tenant_role: normalizeStaffRoleValue(row.tenant_role),
      ui_permissions: Array.isArray(row.ui_permissions)
        ? [...row.ui_permissions]
        : [],
      data_access: {
        salesman_ids: Array.isArray(row.data_access?.salesman_ids)
          ? [...row.data_access.salesman_ids]
          : [],
      },
    });
  };

  const onDelete = async () => {
    if (!deleteId) return;
    try {
      await tenantStaffService.remove(deleteId);
      toast.success("Removed");
      if (editingId === deleteId) reset();
      setDeleteId("");
      await load();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Delete failed");
    }
  };

  const getSalesmanAccessLabel = (row) => {
    const count = row.data_access?.salesman_ids?.length || 0;
    return count ? `${count} selected` : "All salesmen";
  };

  return (
    <section className="space-y-6">
      <Card>
        <h2 className="text-xl font-bold text-slate-900">Staff access</h2>
        <p className="mt-1 text-sm text-slate-500">
          Create users for your organization with module access. For sales and
          purchase documents you can grant Read only or Read &amp; write. Link
          salesmen under data access so staff only see their own documents.
          Dimensions and Support are not available to staff accounts.
        </p>
      </Card>

      <Card>
        <h3 className="text-base font-bold text-slate-900">Predefined access</h3>
        <p className="mt-1 text-sm text-slate-500">
          Name a set of module and salesman rights, save it, then pick it later
          to prefill the staff form.
        </p>
        <div className="mt-4 grid gap-3 md:grid-cols-[1fr_auto_1fr_auto]">
          <FormInput
            label="Access name"
            placeholder="e.g. Salesman"
            value={presetName}
            onChange={(e) => setPresetName(e.target.value)}
          />
          <div className="flex items-end">
            <Button
              type="button"
              onClick={savePreset}
              disabled={savingPreset}
            >
              {savingPreset ? "Saving…" : "Save current as predefined"}
            </Button>
          </div>
          <label className="block text-sm">
            <span className="mb-1 block font-medium text-slate-700">
              Apply predefined access
            </span>
            <select
              className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm"
              value={selectedPresetId}
              onChange={(event) => {
                const value = event.target.value;
                if (!value) {
                  setSelectedPresetId("");
                  return;
                }
                applyPreset(value);
              }}
            >
              <option value="">Select predefined access…</option>
              {presets.map((preset) => (
                <option key={preset.id} value={preset.id}>
                  {preset.name}
                </option>
              ))}
            </select>
          </label>
          <div className="flex items-end">
            <Button
              type="button"
              variant="secondary"
              disabled={!selectedPresetId}
              onClick={() => setDeletePresetId(selectedPresetId)}
            >
              Delete selected
            </Button>
          </div>
        </div>
      </Card>

      <Card>
        <form className="space-y-4" onSubmit={onSubmit}>
          <div className="grid gap-4 md:grid-cols-2">
            <FormInput
              label="Name (login)"
              required
              value={form.username}
              onChange={(e) =>
                setForm((p) => ({ ...p, username: e.target.value }))
              }
            />
            <FormInput
              label="Email"
              required
              type="email"
              value={form.email}
              onChange={(e) =>
                setForm((p) => ({ ...p, email: e.target.value }))
              }
            />
            <div>
              <FormInput
                as="select"
                label="User role"
                required
                value={form.tenant_role}
                onChange={(e) =>
                  setForm((p) => ({ ...p, tenant_role: e.target.value }))
                }
              >
                <option value="">Select role</option>
                {staffRoleOptions(form.tenant_role).map((role) => (
                  <option key={role.value} value={role.value}>
                    {role.label}
                  </option>
                ))}
              </FormInput>
              {isPartnerRole(form.tenant_role) ? (
                <p className="mt-1 text-xs text-slate-500">
                  Partner can see all customers and suppliers. Other rights stay
                  limited to the modules selected below.
                </p>
              ) : null}
            </div>
            <FormInput
              label={editingId ? "New password (optional)" : "Password"}
              required={!editingId}
              type="password"
              value={form.password}
              onChange={(e) =>
                setForm((p) => ({ ...p, password: e.target.value }))
              }
            />
          </div>

          <div>
            <p className="mb-2 text-sm font-semibold text-slate-800">
              Salesman data access
            </p>
            <p className="mb-2 text-xs text-slate-500">
              Leave all unchecked for full salesman access. Select one or more
              to restrict invoices, orders, and sales reports to those salesmen.
            </p>
            <div className="space-y-3 rounded-2xl border border-slate-200 bg-slate-50/80 p-4">
              {salesmen.length ? (
                <div className="flex flex-wrap gap-2">
                  {salesmen.map((salesman) => (
                    <label
                      key={salesman.id}
                      className="inline-flex cursor-pointer items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm shadow-sm"
                    >
                      <input
                        type="checkbox"
                        className="rounded border-slate-300"
                        checked={(form.data_access?.salesman_ids || []).includes(
                          salesman.id,
                        )}
                        onChange={() => toggleSalesmanAccess(salesman.id)}
                      />
                      {salesman.code ? `${salesman.code} - ` : ""}
                      {salesman.name}
                    </label>
                  ))}
                </div>
              ) : (
                <p className="text-sm text-slate-500">No salesmen found.</p>
              )}
            </div>
          </div>

          <div>
            <p className="mb-2 text-sm font-semibold text-slate-800">
              Module permissions
            </p>
            <div className="space-y-4 rounded-2xl border border-slate-200 bg-slate-50/80 p-4">
              {TENANT_UI_PERMISSION_GROUPS.map((group) => (
                <div key={group.label}>
                  <p className="mb-2 text-xs font-bold uppercase tracking-wide text-slate-500">
                    {group.label}
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {group.keys
                      .filter((k) => !k.hidden)
                      .map((k) =>
                        k.accessMode ? (
                          <label
                            key={k.id}
                            className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm shadow-sm"
                          >
                            {k.label}
                            <select
                              className={accessSelectClassName}
                              value={getModuleAccessMode(
                                form.ui_permissions,
                                k.id,
                              )}
                              onChange={(event) =>
                                setAccessMode(k.id, event.target.value)
                              }
                            >
                              <option value="none">No access</option>
                              <option value="read">Read only</option>
                              <option value="write">Read &amp; write</option>
                            </select>
                          </label>
                        ) : (
                          <label
                            key={k.id}
                            className="inline-flex cursor-pointer items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm shadow-sm"
                          >
                            <input
                              type="checkbox"
                              className="rounded border-slate-300"
                              checked={form.ui_permissions.includes(k.id)}
                              onChange={() => togglePerm(k.id)}
                            />
                            {k.label}
                          </label>
                        ),
                      )}
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={saving}>
              {saving ? "Saving…" : editingId ? "Update" : "Create staff user"}
            </Button>
            {editingId ? (
              <Button type="button" variant="secondary" onClick={reset}>
                Cancel
              </Button>
            ) : null}
          </div>
        </form>
      </Card>

      <ConfirmModal
        open={Boolean(deleteId)}
        title="Remove staff user"
        description="This user will no longer be able to sign in."
        onCancel={() => setDeleteId("")}
        onConfirm={onDelete}
      />

      <ConfirmModal
        open={Boolean(deletePresetId)}
        title="Remove predefined access"
        description="Staff already created from this template keep their current rights."
        onCancel={() => setDeletePresetId("")}
        onConfirm={onDeletePreset}
      />

      <Card>
        <div className="flex flex-col gap-2 sm:flex-row">
          <FormInput
            placeholder="Search login, email, or role"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                setAppliedSearch(search);
              }
            }}
          />
          <Button
            type="button"
            variant="secondary"
            onClick={() => setAppliedSearch(search)}
          >
            Search
          </Button>
        </div>
      </Card>

      <StateView
        loading={loading}
        error={error}
        isEmpty={!loading && !error && rows.length === 0}
        emptyMessage="No staff users yet."
      >
        <Card className="overflow-hidden p-0">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] text-sm">
              <thead className="bg-slate-50 text-left text-xs font-bold uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-4 py-3">Login</th>
                  <th className="px-4 py-3">Email</th>
                  <th className="px-4 py-3">Role</th>
                  <th className="px-4 py-3">Modules</th>
                  <th className="px-4 py-3">Salesmen</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {filteredRows.map((row) => (
                  <tr key={row.id}>
                    <td className="px-4 py-3 font-semibold text-slate-800">
                      {row.username}
                    </td>
                    <td className="px-4 py-3 text-slate-600">{row.email}</td>
                    <td className="px-4 py-3 text-slate-600">
                      {row.tenant_role || "—"}
                    </td>
                    <td className="px-4 py-3 text-slate-600">
                      {(row.ui_permissions || []).length} selected
                    </td>
                    <td className="px-4 py-3 text-slate-600">
                      {getSalesmanAccessLabel(row)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <span className="inline-flex gap-1">
                        <IconButton
                          icon="edit"
                          label="Edit"
                          onClick={() => onEdit(row)}
                        />
                        <IconButton
                          icon="delete"
                          label="Delete"
                          onClick={() => setDeleteId(row.id)}
                        />
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      </StateView>
    </section>
  );
};

export default TenantStaffPage;
