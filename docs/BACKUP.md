# Backup and restore

The revision history (what each source said, and when it changed) cannot be downloaded again. The working copy lives in
`state/` in the private R2 bucket and is overwritten by every update. `scripts/backup_state.py` keeps dated copies beside
it, in `backup/weekly/` (8) and `backup/monthly/` (12). The update workflow makes a copy in the first run of each week
and month that publishes something, reads it back and checks it. A failed backup opens an issue and does not stop the site.

## Restoring

Nothing here changes the live site until step 5.

1. In GitHub, open Actions, choose **Update data and deploy**, and disable the workflow, so nothing overwrites the state.
2. On a computer with the AWS CLI, set `R2_STATE_BUCKET`, `R2_ENDPOINT`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`
   (the values are the repository's Actions secrets and variables; create a new R2 token if they are not at hand).
3. `python scripts/backup_state.py list`, then `python scripts/backup_state.py restore weekly/2026-W52 --to restored`.
   The copy is checked before any file is written.
4. Keep the damaged state: `aws s3 cp "s3://$R2_STATE_BUCKET/state/" "s3://$R2_STATE_BUCKET/damaged-$(date +%F)/" --recursive --endpoint-url "$R2_ENDPOINT"`.
5. `aws s3 cp restored/ "s3://$R2_STATE_BUCKET/state/" --recursive --endpoint-url "$R2_ENDPOINT"`, then enable the workflow and
   run it by hand.

Changes that sources made between the copy and the restore appear as one change on the day of the restore.
