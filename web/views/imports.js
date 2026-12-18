// CSV and JSON imports page (Duty Officer).
import { skeleton, boardError } from "../components.js";
import { S } from "../store.js";
import { importSection, input, click } from "./readiness.js";

export const meta = { title: "CSV and JSON Imports", sub: "Load verified records from a file. Preview first; nothing is saved until you confirm." };
export function render() {
  if (!S.board) return S.boardStatus === "loading" ? skeleton(4, 0) : boardError(S.boardError);
  return importSection();
}
export { input, click };
