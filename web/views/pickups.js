// Pickup Coordination (Duty Officer): post, reopen and cancel shared pickups.
import { skeleton, boardError } from "../components.js";
import { S } from "../store.js";
import { pickupSection } from "./deliveries.js";

export const meta = { title: "Pickup Coordination", sub: "Shared pickups posted from a verified count to a confirmed request. One volunteer claim succeeds." };
export function render() {
  if (!S.board) return S.boardStatus === "loading" ? skeleton(4, 0) : boardError(S.boardError);
  return pickupSection();
}
