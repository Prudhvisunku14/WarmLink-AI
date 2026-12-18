// Supplier Management (Duty Officer): registered supplier accounts, which
// collection points each one owns, and a way into the existing collection-centre
// and inventory screens. Approval decisions live in Approval Requests.
import { safe, num } from "../util.js";
import { emptyState, skeleton, boardError, sectionHead, tile, recordBadge } from "../components.js";
import { S } from "../store.js";
import { tableOf } from "../portal/ui.js";
import { DIR, accountsPanel, loadDirectory } from "./approvals.js";

export const meta = {
  title: "Supplier Management",
  sub: "Registered suppliers, their approval status and the collection points they own.",
};

function points() {
  const hubs = Object.entries(S.board.hubs || {});
  const owners = DIR.data?.owners?.hub || {};
  const rows = hubs.map(([k, h]) => {
    const p = S.board.ops.points[k];
    return `<tr><th scope="row"><span class="cell-name">${safe(h.name)}</span><span class="muted small">${safe(h.organisation || "no organisation given")}</span></th>
      <td>${owners[k] ? safe(owners[k]) : '<span class="badge rs-warn">▲ No owner</span>'}</td><td>${p ? recordBadge(p.status) : ""}</td><td class="num">${num(h.quantity)}</td></tr>`;
  });
  return `<section class="card">${sectionHead("Collection points", "Every collection point on the board and the supplier account that owns it. Stock figures are what was physically counted.",
    `<a class="btn" href="#collection">Collection centre details</a><a class="btn" href="#inventory">Inventory Overview</a>`)}
    ${tableOf(["Collection point", "Owner", "Count status", "<span class=\"num\">On hand</span>"], rows,
      emptyState("No collection points yet", "A collection point appears when an approved supplier records a physically verified count, or when a Duty Officer records one."))}</section>`;
}

export function render() {
  if (!S.board) return S.boardStatus === "loading" ? skeleton(4, 0) : boardError(S.boardError);
  loadDirectory();
  const d = DIR.data;
  const sup = d ? d.accounts.filter((a) => a.role === "supplier") : [];
  const tiles = d ? `<div class="tiles">
    ${tile("Active suppliers", num(sup.filter((a) => a.status === "active").length))}
    ${tile("Awaiting approval", num(sup.filter((a) => a.status === "pending").length), "Open Approval Requests to decide", { go: "approvals", tone: sup.some((a) => a.status === "pending") ? "tile-warn" : "" })}
    ${tile("Collection points", num(Object.keys(S.board.hubs || {}).length))}
    ${tile("Without an owner", num(d.unlinked_hubs.length), "Need a Duty Officer link", { go: "approvals" })}</div>` : "";
  return `${tiles}${accountsPanel("supplier")}${points()}`;
}

export { click } from "./approvals.js";
