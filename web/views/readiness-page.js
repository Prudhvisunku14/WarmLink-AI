// Operational Data Readiness page (Duty Officer).
import { skeleton, boardError } from "../components.js";
import { S } from "../store.js";
import { readinessPanel } from "./readiness.js";

export const meta = { title: "Operational Data Readiness", sub: "What has been confirmed, what is missing and what to collect next. Missing is never zero." };
export function render() {
  if (!S.board) return S.boardStatus === "loading" ? skeleton(4, 0) : boardError(S.boardError);
  return readinessPanel();
}
