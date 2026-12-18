// Backup Recommendations (Duty Officer): which pickup needs a backup. Read-only.
import { backupCardsPanel } from "./backup.js";
export const meta = { title: "Backup Recommendations", sub: "Which pickup needs a backup, with verified replacement options. Nothing is assigned automatically." };
export const render = () => backupCardsPanel();
