const Svg = ({ children, className = "h-5 w-5" }) => (
  <svg
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.8"
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    aria-hidden="true"
  >
    {children}
  </svg>
);

const ICONS = {
  sales: (
    <>
      <path d="M4 19V5" />
      <path d="M4 19h16" />
      <path d="m7 14 4-4 3 3 5-6" />
    </>
  ),
  purchases: (
    <>
      <path d="M6 7h15l-1.4 8H8.2L6 7Z" />
      <path d="M6 7 5 4H3" />
      <circle cx="9" cy="20" r="1.3" />
      <circle cx="18" cy="20" r="1.3" />
    </>
  ),
  profit: (
    <>
      <path d="M12 3v18" />
      <path d="M8 8.5c.6-1.4 2-2.3 4-2.3 2.4 0 4 1.2 4 3s-1.4 2.6-4 3.2c-2.6.6-4 1.5-4 3.2s1.7 3 4 3c2 0 3.5-.8 4.1-2.2" />
    </>
  ),
  cash: (
    <>
      <rect x="3" y="6" width="18" height="12" rx="2.5" />
      <circle cx="12" cy="12" r="2.4" />
      <path d="M7 12h.01M17 12h.01" />
    </>
  ),
  outstanding: (
    <>
      <path d="M12 3v18" />
      <path d="M5 8h6" />
      <path d="M13 16h6" />
      <path d="m8 5-3 3 3 3" />
      <path d="m16 13 3 3-3 3" />
    </>
  ),
  stock: (
    <>
      <path d="M4 7.5 12 3l8 4.5-8 4.5L4 7.5Z" />
      <path d="M4 7.5V16.5L12 21l8-4.5V7.5" />
      <path d="M12 12v9" />
    </>
  ),
  journal: (
    <>
      <path d="M6 4h9l3 3v13H6z" />
      <path d="M15 4v3h3" />
      <path d="M9 12h6M9 16h4" />
    </>
  ),
  activity: (
    <>
      <path d="M12 8v5l3 2" />
      <circle cx="12" cy="13" r="8" />
      <path d="M9 3h6" />
    </>
  ),
  customers: (
    <>
      <path d="M16 20v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2" />
      <circle cx="10" cy="7" r="3.2" />
      <path d="M20 8v6M17 11h6" />
    </>
  ),
  suppliers: (
    <>
      <path d="M3 21h18" />
      <path d="M5 21V8l7-4 7 4v13" />
      <path d="M9 21v-6h6v6" />
    </>
  ),
  products: (
    <>
      <path d="M4 7.5 12 3l8 4.5-8 4.5L4 7.5Z" />
      <path d="M4 7.5V16.5L12 21l8-4.5V7.5" />
    </>
  ),
  raw: (
    <>
      <path d="M5 12h14" />
      <rect x="6" y="7" width="12" height="10" rx="2" />
    </>
  ),
  warehouse: (
    <>
      <path d="M3 21h18" />
      <path d="M5 21V8l7-4 7 4v13" />
      <path d="M9 21v-6h6v6" />
    </>
  ),
  opening: (
    <>
      <path d="M12 3v18" />
      <path d="m7 8 5-5 5 5" />
      <path d="M5 21h14" />
    </>
  ),
  invoice: (
    <>
      <path d="M7 3h8l4 4v14H7z" />
      <path d="M15 3v4h4" />
      <path d="M10 12h6M10 16h4" />
    </>
  ),
  receipt: (
    <>
      <path d="M7 4h10v16l-2-1.4-2 1.4-2-1.4-2 1.4-2-1.4z" />
      <path d="M10 9h4M10 13h4" />
    </>
  ),
  payment: (
    <>
      <rect x="3" y="7" width="18" height="11" rx="2" />
      <path d="M3 11h18" />
    </>
  ),
  expense: (
    <>
      <circle cx="12" cy="12" r="8" />
      <path d="M12 8v8M9.5 10.5c.5-1 1.4-1.5 2.5-1.5 1.4 0 2.3.7 2.3 1.7S13.4 12.4 12 12.7c-1.4.3-2.3.8-2.3 1.8s.9 1.7 2.3 1.7c1.1 0 2-.5 2.5-1.4" />
    </>
  ),
  check: (
    <>
      <circle cx="12" cy="12" r="8" />
      <path d="m8.5 12.2 2.3 2.3 4.7-5" />
    </>
  ),
  alert: (
    <>
      <path d="M12 4 3.5 19h17L12 4Z" />
      <path d="M12 10v4M12 16.5h.01" />
    </>
  ),
  refresh: (
    <>
      <path d="M20 11a8 8 0 1 0-2.3 6.3" />
      <path d="M20 4v7h-7" />
    </>
  ),
};

export const DashIcon = ({ name, className }) => (
  <Svg className={className}>{ICONS[name] || ICONS.journal}</Svg>
);

export const IconWell = ({ name, accent, className = "" }) => (
  <span
    className={`dash-icon ${className}`}
    style={{ "--icon-accent": accent }}
  >
    <DashIcon name={name} />
  </span>
);
