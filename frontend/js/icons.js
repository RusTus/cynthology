// Cairnstone NAS icon set: original line icons (24x24, round strokes) on gradient tiles.
const ICONS = {
  m365: '<path d="M7.5 18.5h10a4 4 0 0 0 .6-7.95A5.5 5.5 0 0 0 7.6 9.1 4.7 4.7 0 0 0 7.5 18.5z"/><path d="M12 11.5v5M9.8 14.3 12 16.5l2.2-2.2"/>',
  mymail: '<rect x="3" y="5.5" width="18" height="13" rx="2"/><path d="m3.6 7 8.4 6.2L20.4 7"/><circle cx="18.5" cy="17.5" r="3.2"/><path d="M17.2 17.5l1 1 1.6-1.8"/>',
  m365me: '<path d="M7.5 15.5h10a4 4 0 0 0 .6-7.95A5.5 5.5 0 0 0 7.6 6.1 4.7 4.7 0 0 0 7.5 15.5z"/><circle cx="12" cy="17.2" r="1.6"/><path d="M8.8 21.3a3.4 3.4 0 0 1 6.4 0"/>',
  vmware: '<rect x="3.5" y="4" width="17" height="10.5" rx="1.8"/><rect x="7" y="7" width="6" height="4.5" rx=".8"/><path d="M16 9.2h1.5"/><path d="M12 17.5v2.5M9.8 18.4 12 20.6l2.2-2.2"/>',
  mail: '<rect x="3" y="5.5" width="18" height="13" rx="2"/><path d="m3.6 7 8.4 6.2L20.4 7"/>',
  pbs: '<rect x="4" y="4" width="16" height="5" rx="1.4"/><rect x="4" y="10.5" width="16" height="5" rx="1.4"/><path d="M7.5 6.5h.01M7.5 13h.01M12 17.5v2.8M9.9 18.6 12 20.7l2.1-2.1"/>',
  gitserver: '<circle cx="7" cy="5.5" r="2"/><circle cx="7" cy="18.5" r="2"/><circle cx="17" cy="8.5" r="2"/><path d="M7 7.5v9M17 10.5c0 3.5-4 3.5-8.2 6.4"/>',
  help: '<circle cx="12" cy="12" r="8.5"/><path d="M9.6 9.6a2.5 2.5 0 1 1 3.4 2.3c-.6.3-1 .8-1 1.5v.6M12 16.8h.01"/>',
  migrate: '<rect x="2.5" y="6" width="7" height="12" rx="1.5"/><rect x="14.5" y="6" width="7" height="12" rx="1.5"/><path d="M10.5 10h3.5M12.5 8l2 2-2 2M13.5 14H10M11.5 12l-2 2 2 2"/>',
  photos: '<rect x="3.5" y="5" width="17" height="14" rx="2.2"/><circle cx="9" cy="10" r="1.8"/><path d="M4.5 17.5l4.8-4.6 3.2 3 2.5-2.4 4.5 4"/>',
  calendar: '<rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M3.5 9.5h17M8 3v4M16 3v4"/><path d="M7.5 13h2M11 13h2M14.5 13h2M7.5 16.5h2M11 16.5h2"/>',
  contacts: '<rect x="4.5" y="3.5" width="14" height="17" rx="2"/><circle cx="11.5" cy="10" r="2.6"/><path d="M7.5 16.5a4 4 0 0 1 8 0M20.5 7v2M20.5 11.5v2"/>',
  capture: '<rect x="2.5" y="6" width="19" height="12" rx="1.8"/><circle cx="8" cy="12" r="2.2"/><circle cx="16" cy="12" r="2.2"/><path d="M10.2 12h3.6M6 18l1.5-2.5h9L18 18"/>',
  livetv: '<rect x="3" y="6.5" width="18" height="12" rx="2"/><path d="M8.5 2.5 12 6.5l3.5-4M8 21.5h8"/><circle cx="17.5" cy="10" r=".6"/>',
  surveillance: '<path d="M3.5 9.5 16 6l1.5 5.2L5 14.7z"/><path d="M10 13l1.2 4.2H7M7 17.2v2.3M17.5 9.5l3-1.2v3.4l-3-.6"/>',
  downloads: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5v8M8.5 12.5 12 16l3.5-3.5"/>',
  activebackup: '<rect x="3.5" y="5" width="17" height="11" rx="1.6"/><path d="M2.5 19h19"/><path d="M12 8v5M9.8 10.8 12 13l2.2-2.2"/>',
  vmm: '<rect x="3.5" y="4.5" width="17" height="11.5" rx="1.8"/><path d="M9 19.5h6M12 16v3.5"/><rect x="7" y="7.5" width="6" height="5" rx=".8"/><path d="M15 8.5h2.5M15 11.5h2.5"/>',
  files: '<path d="M3.5 7.5a2 2 0 0 1 2-2h3.6l2 2h7.4a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/><path d="M3.5 10.5h17"/>',
  storage: '<rect x="4" y="4.5" width="16" height="6.5" rx="1.8"/><rect x="4" y="13" width="16" height="6.5" rx="1.8"/><path d="M7.5 7.75h.01M7.5 16.25h.01M11 7.75h5M11 16.25h5"/>',
  control: '<path d="M5 7h8M17 7h2M5 12h2M11 12h8M5 17h10"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="17" r="2"/>',
  appcenter: '<path d="M12 3.5l7.5 4v9l-7.5 4-7.5-4v-9z"/><path d="M4.5 7.5l7.5 4 7.5-4M12 11.5v9M8.25 5.5l7.5 4"/>',
  containers: '<rect x="3.5" y="12" width="7.5" height="7" rx="1.2"/><rect x="13" y="12" width="7.5" height="7" rx="1.2"/><rect x="8.25" y="4.5" width="7.5" height="7" rx="1.2"/><path d="M6 14.5v2.2M8.5 14.5v2.2M15.5 14.5v2.2M18 14.5v2.2M10.75 7v2.2M13.25 7v2.2"/>',
  logs: '<path d="M7 3.5h8l4 4v12a1.5 1.5 0 0 1-1.5 1.5h-10.5a1.5 1.5 0 0 1-1.5-1.5V5a1.5 1.5 0 0 1 1.5-1.5z"/><path d="M14.5 3.5V8H19M8.5 12h7M8.5 15h7M8.5 18h4"/>',
  san: '<ellipse cx="12" cy="5.2" rx="6" ry="2.4"/><path d="M6 5.2v6.4c0 1.3 2.7 2.4 6 2.4s6-1.1 6-2.4V5.2M6 8.4c0 1.3 2.7 2.4 6 2.4s6-1.1 6-2.4M12 14v5.3M7.2 19.3h9.6"/><circle cx="5.4" cy="19.3" r="1.8"/><circle cx="18.6" cy="19.3" r="1.8"/>',
  webstation: '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.4 2.4 3.6 5.2 3.6 8.5s-1.2 6.1-3.6 8.5c-2.4-2.4-3.6-5.2-3.6-8.5S9.6 5.9 12 3.5z"/>',
  backup: '<path d="M7 18.5a4.5 4.5 0 0 1-.6-8.96A6 6 0 0 1 18 10.5a4 4 0 0 1-.5 8z"/><path d="M12 16v-5.5M9.5 13l2.5-2.5 2.5 2.5"/>',
  cloudsync: '<path d="M7 18.5a4.5 4.5 0 0 1-.6-8.96A6 6 0 0 1 18 10.5a4 4 0 0 1-.5 8z"/><path d="M9.2 13.2a3 3 0 0 1 5.3-1.2M14.8 14.8a3 3 0 0 1-5.3 1.2"/><path d="M14.6 10.4v1.8h-1.8M9.4 17.6v-1.8h1.8"/>',
  antivirus: '<path d="M12 3.5l7 2.8v5.2c0 4.4-3 7.8-7 9-4-1.2-7-4.6-7-9V6.3z"/><path d="M9 12.2l2.1 2.1 4-4.3"/>',
  assistant: '<path d="M12 3l1.6 4.4L18 9l-4.4 1.6L12 15l-1.6-4.4L6 9l4.4-1.6z"/><path d="M18.5 14.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z"/>',
  diskimages: '<ellipse cx="12" cy="6" rx="7.5" ry="2.8"/><path d="M4.5 6v12c0 1.5 3.4 2.8 7.5 2.8s7.5-1.3 7.5-2.8V6"/><path d="M4.5 12c0 1.5 3.4 2.8 7.5 2.8s7.5-1.3 7.5-2.8"/>',
  snapshots: '<path d="M4 12a8 8 0 1 0 2.4-5.7"/><path d="M4 4.5v4h4"/><path d="M12 8v4.5l3 1.8"/>',
  space: '<rect x="3.5" y="4" width="17" height="16" rx="2"/><path d="M12 4v16M12 11h8.5M16.2 11v9"/>',
  monitor: '<path d="M3.5 12.5h3.5l2.5-6 5 12 2.5-6h3.5"/>',
  personal: '<circle cx="12" cy="8.5" r="3.8"/><path d="M5 20a7 7 0 0 1 14 0"/>',
  // Control Panel items
  cp_shares: '<path d="M3.5 7.5a2 2 0 0 1 2-2h3.6l2 2h7.4a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/><circle cx="12" cy="12.3" r="1.7"/><path d="M9 17c.4-1.6 1.6-2.4 3-2.4s2.6.8 3 2.4"/>',
  cp_services: '<path d="M5 8.5h12.5M14.5 5.5l3 3-3 3"/><path d="M19 15.5H6.5M9.5 12.5l-3 3 3 3"/>',
  cp_users: '<circle cx="9" cy="8.5" r="3.2"/><path d="M3.5 19.5a5.5 5.5 0 0 1 11 0"/><circle cx="16.5" cy="9.5" r="2.5"/><path d="M15.5 14.2a4.5 4.5 0 0 1 5 5.3"/>',
  cp_network: '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.4 2.3 3.6 5.1 3.6 8.5s-1.2 6.2-3.6 8.5c-2.4-2.3-3.6-5.1-3.6-8.5S9.6 5.8 12 3.5z"/>',
  cp_privileges: '<rect x="4" y="10.5" width="11" height="9" rx="1.8"/><path d="M6.8 10.5V8a2.7 2.7 0 0 1 5.4 0v2.5M9.5 14.2v2"/><path d="M15.5 6.5l1.6 1.6 3.4-3.4"/>',
  cp_portal: '<rect x="3.5" y="4.5" width="17" height="15" rx="2"/><path d="M3.5 8.5h17"/><circle cx="12" cy="13" r="2"/><path d="M8.5 17.5c.7-1.6 2-2.4 3.5-2.4s2.8.8 3.5 2.4"/>',
  cp_snmp: '<path d="M3.5 12h3l2-5 3.5 10 2.5-7 1.5 2h4.5"/>',
  cp_wall: '<rect x="2.5" y="4" width="19" height="12.5" rx="2"/><path d="M8 20h8M12 16.5V20M6 12.5l3-3 2.5 2 3.5-4 3 3"/>',
  cp_firewall: '<rect x="3.5" y="5" width="17" height="14" rx="2"/><path d="M3.5 9.7h17M3.5 14.3h17M9 5v4.7M15 9.7v4.6M9 14.3V19"/>',
  cp_external: '<circle cx="11" cy="12" r="7.5"/><path d="M3.5 12h15M11 4.5c2 2 3 4.5 3 7.5s-1 5.5-3 7.5c-2-2-3-4.5-3-7.5s1-5.5 3-7.5z"/><path d="M16.5 4.5h4v4M20.5 4.5l-5 5"/>',
  cp_history: '<path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3"/><path d="M4 4.5v3.2h3.2"/><path d="M12 8v4.3l2.8 1.8"/>',
  cp_tasks: '<rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M3.5 9.5h17M8 3v4M16 3v4"/><path d="M8.5 14.5l2 2 4-4"/>',
  cp_domain: '<rect x="9" y="3.5" width="6" height="5" rx="1"/><rect x="3.5" y="15.5" width="6" height="5" rx="1"/><rect x="14.5" y="15.5" width="6" height="5" rx="1"/><path d="M12 8.5v3.5M6.5 15.5V12h11v3.5"/>',
  cp_vpn: '<path d="M12 3.5l7 2.8v5.2c0 4.3-2.9 7.6-7 9-4.1-1.4-7-4.7-7-9V6.3z"/><rect x="9" y="11" width="6" height="4.5" rx="1"/><path d="M10.2 11V9.6a1.8 1.8 0 0 1 3.6 0V11"/>',
  cp_security: '<path d="M12 3.5l7 2.8v5.2c0 4.3-2.9 7.6-7 9-4.1-1.4-7-4.7-7-9V6.3z"/><path d="M8.8 12l2.2 2.2 4.2-4.4"/>',
  cp_advisor: '<path d="M11 3.5l6.5 2.6v4.4"/><path d="M11 20.5c-3.8-1.3-6.5-4.4-6.5-8.4V6.1L11 3.5"/><circle cx="15.5" cy="15" r="3.6"/><path d="M18.1 17.6l2.4 2.4"/>',
  cp_myhw: '<rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 4v2M15 4v2M9 18v2M15 18v2M4 9h2M4 15h2M18 9h2M18 15h2"/>',
  cp_power: '<path d="M12 3.5v7.5"/><path d="M7.4 6.3a7.2 7.2 0 1 0 9.2 0"/>',
  cp_general: '<path d="M5 7h8M17 7h2M5 12h2M11 12h8M5 17h10"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="17" r="2"/>',
  cp_info: '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.8h.01"/>',
  cp_notify: '<path d="M6.5 16.5V11a5.5 5.5 0 0 1 11 0v5.5l1.5 1.5H5z"/><path d="M10 20.5a2.2 2.2 0 0 0 4 0"/>',
  cp_ups: '<rect x="3.5" y="7.5" width="15" height="9" rx="2"/><path d="M20.5 10.5v3"/><path d="M11.5 9l-2.5 3.5h3.5L10 16"/>',
  cp_usb: '<path d="M12 3.5v13.5"/><path d="M9.5 6l2.5-2.5L14.5 6"/><path d="M12 13l-4.5-2.5V8.5M12 11l4-2V7"/><circle cx="7.5" cy="7.5" r="1.1"/><rect x="15" y="5.5" width="2" height="2"/><circle cx="12" cy="18.8" r="1.8"/>',
  cp_update: '<path d="M19.5 12a7.5 7.5 0 0 1-12.8 5.3M4.5 12a7.5 7.5 0 0 1 12.8-5.3"/><path d="M17.5 3.5v3.3h-3.3M6.5 20.5v-3.3h3.3"/>',
  hdd: '<rect x="4.5" y="3.5" width="15" height="17" rx="2"/><circle cx="12" cy="10.5" r="3.5"/><path d="M12 10.5h.01M8 17.5h.01M16 17.5h.01"/>',
  ssd: '<rect x="3.5" y="6" width="17" height="12" rx="2"/><path d="M7 10h4M7 13.5h7M16.5 10.5h.01"/>',
  // taskbar
  menu: '<rect x="4" y="4" width="6.5" height="6.5" rx="1.6"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.6"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.6"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.6"/>',
  eject: '<path d="M12 5.5l6.5 7.5h-13z"/><path d="M5.5 18h13"/>',
  search: '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5 5"/>',
  user: '<circle cx="12" cy="8.5" r="3.8"/><path d="M5 20a7 7 0 0 1 14 0"/>',
};

const ICON_GRADIENTS = {
  help: ["#94a3b8", "#475569"],
  migrate: ["#38bdf8", "#0369a1"],
  photos: ["#fbbf24", "#ea580c"],
  calendar: ["#fb7185", "#dc2626"],
  contacts: ["#38bdf8", "#0e7490"],
  search: ["#a78bfa", "#4338ca"],
  capture: ["#f59e0b", "#b45309"],
  livetv: ["#a78bfa", "#6d28d9"],
  surveillance: ["#f87171", "#b91c1c"],
  downloads: ["#4ade80", "#0891b2"],
  activebackup: ["#34d399", "#0f766e"],
  vmm: ["#38bdf8", "#4f46e5"],
  files: ["#fbbf24", "#f59e0b"],
  storage: ["#22c3d1", "#1b7f99"],
  control: ["#8393ad", "#4a5a73"],
  appcenter: ["#ff8a65", "#e8505b"],
  containers: ["#4fa8ff", "#2563eb"],
  backup: ["#34d399", "#059669"],
  cloudsync: ["#38bdf8", "#0284c7"],
  antivirus: ["#4ade80", "#15803d"],
  webstation: ["#38bdf8", "#0369a1"],
  gitserver: ["#fb923c", "#c2410c"],
  m365: ["#38bdf8", "#2563eb"],
  mymail: ["#93c5fd", "#2563eb"],
  m365me: ["#7dd3fc", "#0ea5e9"],
  vmware: ["#4ade80", "#15803d"],
  pbs: ["#fb923c", "#c2410c"],
  mail: ["#60a5fa", "#1d4ed8"],
  san: ["#22d3ee", "#0e7490"],
  logs: ["#94a3b8", "#334155"],
  snapshots: ["#9aa5ff", "#5b5bd6"],
  diskimages: ["#22d3ee", "#0e7490"],
  assistant: ["#c084fc", "#6d28d9"],
  space: ["#2dd4bf", "#0f766e"],
  monitor: ["#c58cff", "#7c3aed"],
  personal: ["#94a3b8", "#475569"],
  cp_shares: ["#fbbf24", "#f59e0b"], cp_services: ["#4fa8ff", "#2563eb"], cp_users: ["#2dd4bf", "#0d9488"],
  cp_network: ["#60a5fa", "#4f46e5"], cp_security: ["#34d399", "#059669"], cp_power: ["#f87171", "#b91c1c"], cp_myhw: ["#2fb6c9", "#1f5f8c"], cp_advisor: ["#a3e635", "#16a34a"], cp_firewall: ["#fb7185", "#e11d48"], cp_privileges: ["#f472b6", "#a21caf"], cp_portal: ["#a78bfa", "#6d28d9"], cp_snmp: ["#fb923c", "#c2410c"], cp_wall: ["#22d3ee", "#0e7490"], cp_tasks: ["#fbbf24", "#d97706"], cp_domain: ["#60a5fa", "#2563eb"], cp_vpn: ["#2dd4bf", "#4f46e5"], cp_external: ["#38bdf8", "#7c3aed"], cp_general: ["#8393ad", "#4a5a73"],
  cp_info: ["#38bdf8", "#0284c7"], cp_notify: ["#fb923c", "#ea580c"], cp_ups: ["#facc15", "#ca8a04"],
  cp_usb: ["#22c3d1", "#1b7f99"], cp_update: ["#34d399", "#0e9f6e"], cp_history: ["#c084fc", "#7e22ce"],
};

// A bare line icon (inherits text colour), e.g. for the taskbar.
function svgIcon(name, size = 20) {
  const span = document.createElement("span");
  span.className = "svg-icon";
  span.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ""}</svg>`;
  return span;
}

// An app tile: white line icon on the app's gradient. Falls back to the app's emoji.
function appTile(id, size = 48) {
  const app = (typeof WM !== "undefined" && WM.apps[id]) || {};
  const [a, b] = ICON_GRADIENTS[id] || [app.color || "#64748b", app.color || "#475569"];
  const tile = document.createElement("div");
  tile.className = "app-tile";
  tile.style.cssText = `width:${size}px;height:${size}px;border-radius:${Math.round(size * 0.27)}px;background:linear-gradient(145deg, ${a}, ${b})`;
  if (ICONS[id]) tile.append(svgIcon(id, Math.round(size * 0.58)));
  else { tile.textContent = app.icon || "•"; tile.style.fontSize = `${Math.round(size * 0.5)}px`; }
  return tile;
}
