// What each signed-in role sees: its navigation and its screens. This is a
// convenience for the interface only: the server checks every request against the
// account, so an entry missing here removes a screen but one added here would
// grant nothing. The role itself always comes from the server (A.account.role).
import * as command from "./views/command.js";
import * as intelligence from "./views/intelligence.js";
import * as collection from "./views/collection.js";
import * as requests from "./views/requests.js";
import * as volunteers from "./views/volunteers.js";
import * as deliveries from "./views/deliveries.js";
import * as inventory from "./views/inventory.js";
import * as activity from "./views/activity.js";
import * as sources from "./views/sources.js";
import * as settingsView from "./views/settings.js";
import * as suppliers from "./views/suppliers.js";
import * as approvals from "./views/approvals.js";
import * as readiness from "./views/readiness-page.js";
import * as imports from "./views/imports.js";
import * as optimisation from "./views/optimisation.js";
import * as backups from "./views/backups.js";
import * as pickups from "./views/pickups.js";
import * as demand from "./views/demand.js";
import * as incoming from "./views/incoming.js";
import * as citizenReports from "./views/reports.js";
import * as queue from "./views/queue.js";
import * as verified from "./views/verified.js";
import * as demandmap from "./views/demandmap.js";
import * as opsmap from "./views/opsmap.js";
import * as analytics from "./views/analytics.js";
import * as demo from "./views/demo.js";
import * as routeintel from "./views/routeintel.js";
import * as whatif from "./views/whatif.js";
import * as automation from "./views/automation.js";
import * as supplier from "./portal/supplier.js";
import * as volunteer from "./portal/volunteer.js";
import { S } from "./store.js";
import { DIR } from "./views/approvals.js";
import { slot as dmSlot } from "./views/demand-core.js";
import { openCount as automationCount } from "./views/automation.js";
const dmCount = () => { const c = dmSlot("summary").data?.counts; return c ? c.pending + c.reports_new : 0; };

const OFFICER_VIEWS = {
  command, intelligence, collection, requests, volunteers, deliveries, inventory, activity, sources,
  settings: settingsView, suppliers, approvals, readiness, imports, optimisation, backups, pickups,
  demand, incoming, reports: citizenReports, queue, verified, demandmap, opsmap, analytics, demo, routeintel, whatif, automation,
};

// The Duty Officer sections. `arg` distinguishes two entries that share a screen; `demoOnly` entries exist only when the server
// was started in Demo Mode (the server also refuses those requests outside it).
const OFFICER_GROUPS = ["Overview", "Live intelligence", "Demand management", "Resource management", "Operations", "Optimisation", "Data management", "Administration"];
const OFFICER_NAV = [
  { group: "Overview", route: "command", label: "Command Centre", icon: "command", count: "command" },
  { group: "Live intelligence", route: "intelligence", arg: "all", label: "Live Shelter Intelligence", icon: "shelters" },
  { group: "Live intelligence", route: "intelligence", arg: "weather", label: "Weather Monitoring", icon: "weather" },
  { group: "Live intelligence", route: "opsmap", label: "Live Operations Map", icon: "layers" },
  { group: "Live intelligence", route: "analytics", label: "Operations Analytics", icon: "overview" },
  { group: "Demand management", route: "demand", label: "Demand Overview", icon: "overview", count: "demand" },
  { group: "Demand management", route: "incoming", label: "Incoming Requests", icon: "requests" },
  { group: "Demand management", route: "reports", label: "Citizen Reports", icon: "alert" },
  { group: "Demand management", route: "queue", label: "Verification Queue", icon: "check" },
  { group: "Demand management", route: "verified", label: "Verified Requirements", icon: "inventory" },
  { group: "Demand management", route: "demandmap", label: "Demand Map", icon: "pin" },
  { group: "Resource management", route: "requests", label: "Shelter Requirements", icon: "requests" },
  { group: "Resource management", route: "suppliers", label: "Supplier Management", icon: "collection" },
  { group: "Resource management", route: "inventory", label: "Inventory Overview", icon: "inventory" },
  { group: "Resource management", route: "volunteers", label: "Volunteer Management", icon: "volunteers" },
  { group: "Operations", route: "pickups", label: "Pickup Coordination", icon: "requests" },
  { group: "Operations", route: "deliveries", label: "Delivery Tracking", icon: "deliveries", count: "deliveries" },
  { group: "Operations", route: "approvals", label: "Approval Requests", icon: "bell", count: "approvals" },
  { group: "Operations", route: "automation", label: "Approval Automation", icon: "check", count: "automation" },
  { group: "Optimisation", route: "optimisation", label: "Allocation Optimisation", icon: "operations" },
  { group: "Optimisation", route: "routeintel", label: "Route Intelligence", icon: "pin" },
  { group: "Optimisation", route: "backups", label: "Backup Recommendations", icon: "alert" },
  { group: "Optimisation", route: "whatif", label: "What-If Simulator", icon: "layers" },
  { group: "Data management", route: "readiness", label: "Operational Data Readiness", icon: "check" },
  { group: "Data management", route: "imports", label: "CSV and JSON Imports", icon: "sources" },
  { group: "Administration", route: "activity", label: "Activity History", icon: "activity" },
  { group: "Administration", route: "demo", label: "Demonstration Control", icon: "operations", demoOnly: true },
  { group: "Administration", route: "settings", label: "Settings", icon: "settings" },
];

export const ROLES = {
  duty_officer: {
    label: "Duty Officer", home: "command", nav: OFFICER_NAV, groups: OFFICER_GROUPS, views: OFFICER_VIEWS,
    publicViews: new Set(["command", "intelligence", "sources", "readiness", "optimisation", "backups"]),
    // Screens that follow board changes. Screens with filters or inputs are left alone.
    boardViews: new Set(["command", "collection", "requests", "volunteers", "deliveries", "inventory", "activity", "sources", "suppliers", "approvals", "readiness", "optimisation", "backups", "pickups", "demand", "incoming", "reports", "queue", "verified", "demandmap"]),
    counts: () => ({
      command: S.board?.ops ? S.board.ops.actions.filter((a) => a.severity !== "info").length : 0,
      deliveries: S.board?.ops ? S.board.ops.totals.active_deliveries : 0,
      approvals: DIR.data ? DIR.data.pending.length : 0,
      demand: dmCount(),
      automation: automationCount(),
    }),
  },
  supplier: { label: "Supplier", home: supplier.HOME, nav: supplier.NAV, views: supplier.VIEWS, publicViews: new Set(), boardViews: new Set(Object.keys(supplier.VIEWS)), counts: supplier.COUNTS },
  volunteer: { label: "Volunteer", home: volunteer.HOME, nav: volunteer.NAV, views: volunteer.VIEWS, publicViews: new Set(), boardViews: new Set(Object.keys(volunteer.VIEWS)), counts: volunteer.COUNTS },
};
