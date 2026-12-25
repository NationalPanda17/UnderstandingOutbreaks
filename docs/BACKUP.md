# Backup and restore

The revision history (what each source said, and when it changed) cannot be downloaded again. Every update
saves its complete state as one archive in `packs/` in the private R2 bucket (`scripts/state_store.py`). The file
`packs/current.json` names the archive in use and is written last, so an update that stops half way through leaves the
previous state in use. The last ten archives are kept. `scripts/backup_state.py` keeps older, dated copies beside them, in `backup/weekly/` (8) and `backup/monthly/` (12). The update workflow makes a copy in the first run of each week
and month that publishes something, reads it back and checks it. A failed backup opens an issue and does not stop the site.

## Restoring

Nothing here changes the live site until step 5.

1. In GitHub, open Actions, choose **Update data and deploy**, and disable the workflow, so nothing overwrites the state.
2. On a computer with the AWS CLI, set `R2_STATE_BUCKET`, `R2_ENDPOINT`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`
   (the values are the repository's Actions secrets and variables; create a new R2 token if they are not at hand).
3. To go back a few runs: list the archives with `aws s3 ls "s3://$R2_STATE_BUCKET/packs/" --endpoint-url "$R2_ENDPOINT"`,
   download one, unpack it in an empty copy of this repository (`tar xzf NAME.tar.gz`), and go to step 5.
4. To go back further: in an empty copy of this repository run `python scripts/state_store.py restore` (if the current
   archive can still be read, this gets everything that is not in a backup), then
   `python scripts/backup_state.py list` and `python scripts/backup_state.py restore weekly/2026-W52 --to state`.
   The copy is checked before any file is written.
5. `python scripts/state_store.py save --allow-fewer` saves it as a new archive. The old ones stay. Then enable the
   workflow and run it by hand.

Changes that sources made between the copy and the restore appear as one change on the day of the restore.
