# AWS rollback plan

*Written for: the engineer running a Phase 5D deployment, and the owner who must know what "undo" means for each step.*

**This plan is written in advance and has never been exercised.** No stack exists. Rollback steps involving CloudFormation behaviour are expectations to be confirmed on the first dev stack.

## Principle

The local application is never modified by a deployment and keeps working throughout: `python run.py` with SQLite and local sign-in is the always-available fallback. Rollback of the cloud build therefore never loses local data, and a failed cloud deployment never needs a local change to be reverted.

## What can go wrong and what to do

| Situation | Action | Data impact |
|---|---|---|
| **First stack creation fails** (`CREATE_FAILED`, then `ROLLBACK_COMPLETE`) | Read the failed event; fix the template; delete the failed stack (a stack in `ROLLBACK_COMPLETE` cannot be updated); redeploy. | Resources with `Retain` (table, bucket) that were already created stay behind: inspect, and delete them by hand if empty. |
| **Update fails** | CloudFormation rolls back to the previous template automatically (`UPDATE_ROLLBACK_COMPLETE`). Fix and retry. If it sticks in `UPDATE_ROLLBACK_FAILED`, continue the rollback skipping the offending resource, then repair it by hand. | None expected. |
| **Bad Lambda code** | Redeploy the previous package (rebuild from the previous commit with `tools/build_lambda_package.py`). A Lambda alias with traffic shifting is *not* configured; this is a full replacement. | None: handlers are idempotent; a request in flight at replacement may fail and be retried by the user. |
| **Bad front-end files** | Re-upload the previous files; the bucket is versioned, so a previous object version can be restored; then invalidate the distribution. | None. |
| **Bad CloudFront / API configuration** | Revert the template and redeploy. CloudFront changes take minutes to propagate. | None. |
| **Wrong `PublicOrigin`** | Redeploy with the right value. Until then, state-changing requests are refused (fail closed). | None. |
| **Events misbehaving** | Set `SchedulesEnabled=false` and redeploy (or disable the four schedule rules); the outbox simply accumulates, and the reconciler rebuilds events from the board log when re-enabled. Messages in a DLQ are not lost: review, fix, then redrive. | None: events never change the board (consumers are recommend-only). |
| **Unexpected cost** | Set the budget, then delete the stack, **and** the retained table and bucket if not needed. Disable `LocationEnabled` or the Bedrock parameter first if one of those is the cause. | Deleting the table deletes cloud data: confirm first. |
| **Cognito problem** | Cognito holds only credentials; roles, status and profiles live in the application's account records. The account records survive a pool loss, but every user would need a new Cognito user and an administrator-issued temporary password (`CognitoAuthProvider.reconcile` re-applies status to existing Cognito users; it does not create users or passwords, and no bulk re-creation tool has been written). | Passwords only. |
| **Suspected audit tampering** | Run `AuditLog.verify()` per stream; the chain identifies the first broken entry. Restore the table to a point in time before it (see below) into a **new** table; do not overwrite the evidence. | – |
| **Data corruption or a bad write** | DynamoDB point-in-time recovery restores to a new table (up to 35 days in the past). The board keeps 30 days of revisions (`REV#`), so the previous board version can also be re-saved through the normal optimistic path. | A restore takes the table back as a whole, including legitimate later changes. |

## Full teardown (dev)

1. Export anything wanted from the table (nothing in dev is authoritative).
2. Empty the front-end bucket (including old versions), then delete the stack.
3. Delete the retained table and bucket manually after confirming they are not needed.
4. Delete the budget stack last, or leave it: it costs nothing.
5. Confirm in Cost Explorer after a day that charges have stopped.

## Rollback of the *code* in this repository

Phase 5C is uncommitted at the time of writing. Everything it added is in new files (`app/aws/`, `infra/aws/`, `docs/aws-*.md`, `tests/test_aws_*.py`, `tools/`) except small edits to `run.py` (split into `make_parser`, `main`, `build`), `web/api.js`, `web/auth.js`, `web/public-forms.js`, `.env.example` and `.gitignore`. The previous state is the commit that preceded Phase 5C; reverting to it restores the previous behaviour in full. No existing data file, database or demo folder was changed.
