# Restore test runbook

## Result of the first real restore test (11 Dec 2026)

The pre-QI-001 milestone backup (`backup_2026-12-11_10-59-00_milestone_pre_qi001`) was
restored into a sandbox Baserow with the live table structure. The repeatable version of the
test is in `scripts/restore-sandbox/`.

- **First attempt failed:** every BOM and Assembly row and part of Assembly Instructions was
  rejected (select values sent as dicts, read-only formula, autonumber and uuid fields sent
  back). Fixed in PR 21.
- **Second attempt, with the fix:** all 1,284 rows in 9 tables, all links (0 unresolved) and
  676 of 684 attachments came back and match the backup field by field. It took 30 minutes.
- **8 attachments (7 PDFs, 1 PNG on BOM rows 64, 84, 85, 87, 88, 89, 106, 119) are in no
  backup,** including the three full archives from September. They were already missing from
  disk when backups started, so these backups cannot bring them back.
- Restored files kept their bytes but lost their readable names (Baserow showed the storage
  name). Fixed in PR 21: restore now keeps `visible_name`.
- Not in any backup: the tables behind the BOM fields Order Items, PCB, Purchase UoM,
  Consumption UoM, Assembly's Measurement UoM and Suppliers' Odrers. An in-place restore keeps
  those links (the tables are untouched); a rebuild on a fresh Baserow would lose them.

A backup only counts once it has been restored and checked. This runbook restores a real
backup into a **scratch copy** of the ERA database and checks that rows, links, attachments
and the audit log survived. Do it once now, then after any change to `backup_manager.py`,
and at least once a quarter.

> **Never run a restore against the live stack to "see if it works".** `restore_backup`
> deletes every row in every ERA table it is pointed at before it recreates them, and
> restored rows get new Baserow row ids. It takes a safety backup first, but a failed
> restore on the live tables still means downtime and a second restore.

## What a restore does (so you know what to check)

1. Takes a `safety_pre_restore` backup of whatever the target tables hold now.
2. For each table in the archive (lookup tables first, then BOM, Assembly, Instructions):
   deletes all live rows, then recreates the archived rows. Each row gets a **new id**.
3. Re-links rows: every link field is remapped to the new id of the row in the table it
   points to. Links to tables that are not in the archive keep their ids. Links that cannot
   be resolved are dropped, logged, and counted in `unresolved_links`.
4. Uploads attachment bodies from the blob store (`_blobs/`) and attaches them to the new rows.
5. Leaves the live `audit_log.jsonl` alone. The archive's copy is in `audit/audit_log.jsonl`
   and the result reports `audit_log_entries_in_backup`. Audit entries from before the
   restore point at old row ids, so `revert_change` cannot undo them after a restore.

## 1. Prepare a scratch target (about 15 minutes)

1. **Copy the database in Baserow.** In the ERA workspace, open the ERA database menu and
   choose *Duplicate*. Rename the copy `ERA restore test`. Write down its database id and the
   ids of its nine tables (BOM, Assembly, Assembly Instructions, PN Categories, States,
   WI Templates, Manufacturers, Suppliers, Contacts): open each table and read the id from
   the URL.
2. **Make a token that can only reach the copy.** Settings → Database tokens → new token
   `restore-test`. Give it create, read, update and delete on `ERA restore test` **only**
   (not on the workspace, not on ERA). This is what makes it impossible for the test to
   touch production even if an id below is wrong.
## 2. Start a throwaway backend pointed at the copy

This runs on the ERA server, so it needs the owner's written go like any other server change.
The live app is in `/opt/stacks/era` and Baserow in `/opt/stacks/bom`; Baserow listens on
127.0.0.1 only and the live backend reaches it as `http://baserow` on a Docker network, so
the test backend must join that same network (find it with
`docker inspect <live backend container> -f '{{json .NetworkSettings.Networks}}'`).

Run a second backend container next to the live one, with its own backups volume and
every table id set explicitly (if one is missing, discovery falls back to the env defaults,
which are the live table ids):

```bash
# on the WSL host, in a checkout of this branch
cd ERA_BaseRow_Manager
cat > .env.restore-test <<'EOF'
BASEROW_API_URL=http://baserow
BASEROW_TOKEN=<restore-test token>
BASEROW_DATABASE_ID=<copy db id>
BASEROW_TABLE_BOM=<id>
BASEROW_TABLE_ASSEMBLY=<id>
BASEROW_TABLE_INSTRUCTIONS=<id>
BASEROW_TABLE_PN_CATEGORIES=<id>
BASEROW_TABLE_ITEM_STATES=<id>
BASEROW_TABLE_WI_TEMPLATES=<id>
BASEROW_TABLE_MANUFACTURERS=<id>
BASEROW_TABLE_SUPPLIERS=<id>
BASEROW_TABLE_CONTACTS=<id>
BACKEND_PORT=5050
MCP_PORT=8051
EOF
docker compose -p era-restore-test --env-file .env.restore-test up -d --build backend
```

Add the Baserow network to the test backend (for example in a small
`docker-compose.restore-test.yml` override with `networks:` pointing at that network as
`external: true`) and keep its ports on 127.0.0.1, like the live stack.

`-p era-restore-test` gives the container its own `backend-backups` volume, so nothing it
writes lands next to the live backups. Backup and restore use only the table ids above and
the scoped token; they never look tables up by name or log in as a Baserow admin.

Check it is looking at the copy, not at ERA:

```bash
curl -s localhost:5050/api/backup/list            # should be [] (fresh volume)
```

## 3. Take the backup you will restore

1. Take a backup of the untouched copy through the test backend:
   ```bash
   curl -s -X POST localhost:5050/api/backup/create \
        -H 'Content-Type: application/json' -d '{"note":"restore test baseline"}' | tee baseline.json
   ```
2. Record the baseline from `baseline.json`: `metrics.table_row_counts`,
   `metrics.attachment_count`, `metrics.audit_log_entries`. Also note, for 2 top-level
   products, their BOM tree (children and quantities) and one assembly's WI steps.
3. **Damage the copy so the restore has something to undo.** In `ERA restore test`, delete a
   few BOM rows, edit a part's description, remove an image from one item. Write down what
   you changed.

To also prove an **old production backup** restores, copy one live archive and the blob
store into the test volume and restore that instead:

```bash
docker run --rm -v era_backend-backups:/from -v era-restore-test_backend-backups:/to alpine \
  sh -c 'cp /from/<backup_id>.zip /to/ && cp -r /from/_blobs /to/'
```

(Volume names depend on the live compose project name; `docker volume ls` shows them.)

**Best: pull it from the off-site copy instead.** That proves the off-site copy is restorable
too, not just the local volume. A thin backup zip is useless without the blobs its
`attachments/index.json` points to, so fetch both (rclone `copy` only reads from the remote):

```bash
rclone copy offsite:<backup folder>/<backup_id>.zip  /tmp/restore-test/
rclone copy offsite:<backup folder>/_blobs           /tmp/restore-test/_blobs
# then copy /tmp/restore-test/* into the test backend's backups volume
```

## 4. Restore

```bash
curl -s -X POST localhost:5050/api/backup/restore \
     -H 'Content-Type: application/json' -d '{"backup_id":"<backup_id>"}' | tee restore.json
```

A full ERA restore makes one request per row and per attachment, so expect minutes, not
seconds. Watch `docker logs -f era-restore-test-backend-1` for `Failed creating row` and
`Could not resolve link` warnings.

## 5. Check

Pass criteria, all of them:

| Check | How | Pass |
|---|---|---|
| Restore finished | `restore.json` | `"success": true` |
| Safety backup taken | `restore.json` → `safety_backup.backup_id` | present in `/api/backup/list` |
| Every row came back | `restore.json` → `restored_counts` vs baseline `table_row_counts` | equal for all nine tables |
| No broken links | `restore.json` → `unresolved_links` | `0` |
| Attachments came back | `attachments_restored` vs baseline `attachment_count` | equal; open 3 items with images in Baserow and see the image |
| BOM tree intact | Open the copy in Baserow (the ERA UI still points at the live data) and compare the 2 products' Assembly rows, Item and Contains | same children and quantities as the baseline |
| Work instructions intact | The assembly whose WI steps you noted | same step order, text and photos |
| Damage undone | The rows you deleted, the text you edited, the image you removed in step 3.3 | back as they were |
| Audit log archived | `unzip -l <backup_id>.zip` in the test volume | lists `audit/audit_log.jsonl`; `restore.json` → `audit_log_entries_in_backup` equals baseline `audit_log_entries` |
| Live audit log untouched | line count of the test volume's `audit_log.jsonl` before and after | not shorter |
| Missing files recovered | The attachments that are referenced in Baserow but missing on disk (8 known as of Dec 2026) | in the restored copy they open, because restore uploads them again from the blob store |
| Read-only fields | logs | no `Failed creating row` caused by formula, lookup or created-on fields |

Write the outcome (date, backup id, counts, anything that failed) in the project notes.
If a check fails, keep the copy and the logs: they are the bug report.

## 6. Clean up

```bash
docker compose -p era-restore-test down -v     # removes the test container and its volume
rm .env.restore-test
```

Then delete the `restore-test` token and the `ERA restore test` database in Baserow.
