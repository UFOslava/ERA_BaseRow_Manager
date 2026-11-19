# ERA TASKS

> Living action list for the ERA project. Agent 46 adds an item here when Slava's decision or action is needed, and checks this file before starting ERA work.

## Owner action items

- [ ] **QI-001 — review the corrected dry run.** Open `C:\Users\SlavaThereshin\Cure Medical Ltd\ERA BOM - Agent Exchange\ERA BOM - QI-001 Status and Dialogue.md` (full JSON report: `/home/ufoslava/agy-briefs/qi001-migration-report.json`). Confirm the Annex C.1 mapping: Production Use -> Development, Engineerig Use -> Development, EOL -> Use up, Unknown stays Unknown with where-used review. Approve the revised report before applying.
- [ ] **QI-001 — approve the live apply.** After the revised dry run: `cd /home/ufoslava/era-qi-work/backend && python3 -m app.migrate_qi001 --apply --confirm-apply`. It creates a safety backup first.
- [ ] **QI-001 — update the deployment env.** Add the new Baserow table IDs (Approved Manufacturers, Units, Unit Configuration, Unit Events) to `/opt/stacks/era/.env`, then rebuild/redeploy `era-backend`.
- [ ] **D-12 (Lots) — confirm the rules.** Change 6 (Lots) is held until D-12 is confirmed: lot code format, required fields, and relation to units/inventory.
- [ ] **AML policy.** Confirm status "To review" with an empty manufacturer for the 117 legacy MPN/source-only rows, and whether one approved MPN should be required behind a setting.
- [ ] **Backup/restore (D-20).** Decide on a GitHub backup repository and schedule an actual restore test. Current backups are local zips; the `list_changes` audit log is not inside the zips and is never pruned.
- [ ] **Tooling.** Opus quota is short. Default agy coding runs to Google mid-tier (`gemini-4-neon-medium` / `high`), not Pro.

## Agent 46 work queue

- [ ] Update `backend/app/migrate_qi001.py` to the corrected mapping: Production Use -> Development (302), EOL -> Use up, Unknown kept + where-used review; Approved Manufacturers statuses per Claude's answer; rerun the dry run and refresh the report.
- [ ] Add the `list_changes` audit log to the backup archive and verify the restore path.
- [ ] Implement change 6 (Lots) once D-12 is confirmed.
- [ ] Add/refresh tests for the corrected mapping and AML statuses.

## Open (pre-existing)

- [ ] Fix the `Engineerig Use` → `Engineering Use` typo in the Baserow item-state values (State field). Pre-existing and spread across many BOM rows (e.g. items 480, 586, and others). Left unfixed in-place on 2026-09-10 per user request; tracked here instead.
