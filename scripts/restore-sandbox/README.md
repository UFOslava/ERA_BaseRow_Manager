# Restore sandbox

Restores a real backup into a throwaway Baserow + backend that cannot reach the live stack,
then checks every row, link and file against the backup. First run: 11 Dec 2026 (see
docs/RESTORE-TEST.md for what it found). Run it on the server, from a copy of this folder.
It needs about 2.5 GB of free RAM and takes about 45 minutes, most of it the restore itself.

1. `sudo docker compose up -d` starts `sb-baserow` on an internal network with no published
   ports. First start runs Baserow's migrations (about 8 minutes).
2. Dump the live field definitions (read-only, database token):
   `sudo docker compose -f <live compose> exec -T backend python - < dump_fields.py > live_fields.json`
3. Build the same tables and fields in the sandbox and write `sandbox.env`:
   `sudo docker run --rm --network era-restore-sandbox_sandbox -v $PWD:/work -w /app -e PYTHONPATH=/app --entrypoint python <era-backend image> /work/clone_schema.py`
   Links to tables outside the backed-up set (UoM, Orders, PCB) are reported as skipped.
4. Copy the backup zip and `_blobs/` into a new volume `era-restore-sandbox_sb-backups`
   (read the live backups volume read-only).
5. Start a backend that only sleeps:
   `sudo docker run -d --name sb-backend --network era-restore-sandbox_sandbox --env-file sandbox.env -e ERA_AUTH_MODE=off -v era-restore-sandbox_sb-backups:/app/backups -v $PWD:/work -w /app -e PYTHONPATH=/app --entrypoint sleep <era-backend image> infinity`
6. Restore: `sudo docker exec sb-backend python -c "from app.backup_manager import restore_backup as r; print(r('<backup_id>'))"`
7. Check: `sudo docker exec sb-backend python /work/verify.py <backup_id>`. Every table should
   show equal row counts and no differences other than "field missing" for links to tables
   outside the backed-up set.
8. Tear down: `sudo docker rm -f sb-backend && sudo docker compose down -v && sudo docker volume rm era-restore-sandbox_sb-backups`, then delete `sandbox.env`.
