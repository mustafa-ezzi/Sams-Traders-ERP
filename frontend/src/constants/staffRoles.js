export const STAFF_USER_ROLES = [
  { value: "Salesman", label: "Salesman" },
  { value: "Partner", label: "Partner" },
];

export const staffRoleOptions = (currentRole = "") => {
  const role = String(currentRole || "").trim();
  if (
    role &&
    !STAFF_USER_ROLES.some(
      (item) => item.value.toLowerCase() === role.toLowerCase(),
    )
  ) {
    return [...STAFF_USER_ROLES, { value: role, label: role }];
  }
  return STAFF_USER_ROLES;
};

export const isPartnerRole = (role) =>
  String(role || "")
    .trim()
    .toLowerCase()
    .includes("partner");

export const normalizeStaffRoleValue = (role) => {
  const value = String(role || "").trim();
  const match = STAFF_USER_ROLES.find(
    (item) => item.value.toLowerCase() === value.toLowerCase(),
  );
  return match ? match.value : value;
};
