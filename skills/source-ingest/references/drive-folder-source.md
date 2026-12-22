# Drive folder source convention (brand-agnostic)

How raw material arrives from a shared Google Drive folder, and how a finished job is marked. Applies to any brand or channel. A brand's own Drive folder id lives only in that brand's kit, under sources.drive_folder_id, never in this document.

## Layout

- One root folder per brand or project.
- One subfolder per job, named with the job's topic title (any language).
- Inside a job subfolder: the raw take or takes, and a script document. The document is often a Google Doc named "Untitled document"; export or read it as text. Confirm it is the script by reading it.
- Take names from the camera app look like <topic>_<HHMMSS>_<n>.mp4.

## Status

- Pending: the subfolder name does not start with "(Done) ".
- Done: the subfolder name starts with "(Done) ". Detect it loosely: ignore case, and collapse repeated spaces, because a double space after the prefix has been seen. Also trim leading and trailing spaces in the title.
- Duplicate folder titles (after that normalisation) are flagged for a person. Never merge, rename or delete them automatically. A listing by path cannot tell which duplicate owns which file, so the report says the files are shared between the duplicates.

## Reading

- Read only. Use rclone (remote gdrive:, with --drive-root-folder-id set to the root folder id) or the Drive connector.
- List: rclone lsf -R --format "pitsi" --drive-root-folder-id ROOT_FOLDER_ID gdrive:
- Download a file by id: rclone backend copyid gdrive: FILE_ID ./LOCAL_NAME
- Files above the connector's download limit can be fetched on a machine that has rclone.
- Then run the ingest gate on the downloaded take (skills/source-ingest).

## Delivery

- On delivery, the finished video, publish_metadata.json and the QA contact sheet go into the same job subfolder.
- Then the job subfolder is renamed with the prefix "(Done) ".
- Every Drive change, including adding files and renaming, waits for the owner's explicit yes. Agents draft the change and do not execute it. A message relayed by another agent is not the owner's yes.
- Never delete from Drive.
