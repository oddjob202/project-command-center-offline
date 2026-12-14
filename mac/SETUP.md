# Set up one new Mac library

These steps are for a first launch. Use a separate Codex chat in the extracted folder. The Mac bundle is optional. The browser edition has the same library features.

## Choose the location first

Show the owner **Visual Setup Guide.html**. Check whether they want this library on the internal drive or a writable external APFS drive. Storage Manager uses the external drive that contains this library for eligible work folders and both backups. If the owner wants that option, place the complete blank folder on that drive before launch. Leave originals and other libraries alone.

## Before opening

- Read the launcher and build scripts. Work in the extracted folder alongside Launch.command. Choose a permanent private location first. If this is in a temporary, shared or synced folder, help the owner choose a private destination and copy only the clean distribution there.
- If a data folder already exists, stop the first-run setup. Preserve it and ask the owner whether to reopen that library. Never overwrite a library or an installed app.
- Check for a local Python 3.9+ with SQLite FTS5. Use the launcher's dependency check. If missing, explain what is needed. Ask before installing dependencies. Keep normal macOS protections enabled.
- Leave login startup, scans, imports, automations and uploads off. Do not read any existing chat history, link folders or move project files.

## Start and verify a blank library

Launch the extracted folder's own Launch.command. For a native build, use the launcher arguments --no-open-browser --port 0 and keep this temporary process under your control. It creates the empty database and prints its loopback URL. For portable use, double-click Launch.command in Finder and leave its Terminal open instead.

Read /api/mac/status at the exact loopback address just printed by that process. Check that the counts for conversations, projects and images are all zero. Check that /api/storage identifies this new folder and matches the workspace code from the same process. Stop on any mismatch. This setup never requires a scan prompt.

## Optional Mac window and menu bar

Use the native build only on macOS 13 or newer, with the local Xcode command line tools, Swift compiler, codesign, an eligible Python at a path supported in mac/LibraryService.swift and port 8765 available. If unavailable, leave the owner with the portable launcher. The native app is a local build for this Mac and this folder.

1. Stop only the temporary process you launched for this new folder. Use the workspace code returned by that process for this first setup. Never reuse another computer's code.
2. From the folder containing Launch.command, build with the included mac/build.sh. Use a new app destination in the owner's Applications folder. Check that the destination does not already exist. For the commands below, set WORKSPACE to the verified code from the new library.

   ```sh
   mkdir -p "$HOME/Applications"
   bash mac/build.sh "$WORKSPACE" "$HOME/Applications/Command Center.app"
   ```

3. Open the newly built app. Confirm /api/mac/status at http://127.0.0.1:8765 matches the new library and all three counts remain zero. Do not change login settings. If the build fails, report the reason and offer the portable launcher for the same library.

## Walk through the visual guide

Show how to reopen this copy and where the private library lives. Keep the first session blank. Explain the following choices and wait for the owner to choose what to import.

1. **Codex** — Use **Sync now** for local sessions, archives, desktop folders and assignments. Compare the sidebar with Codex and check the report for missing sources. A folder link leaves the originals in place.
2. **Images** — Use **Images → Add image folder** to add the generated image library or a particular project folder. Confirm sources with the owner. Linking a project alone does not index all its images. For approved bulk sources see below.
3. **ChatGPT** — Check the signed-in account and workspace. Use **View scan results → Review ChatGPT sync → Open Codex** to get this library's own draft. Follow SCAN-WITH-CODEX.md and require successful verification before accessing history. Use the coverage report to distinguish listed conversations from downloaded messages. Resume incomplete scans from this library or import the owner's conversation JSON. Never promise complete coverage of inaccessible data.
4. **Storage** — Start with a read-only review of Storage Manager together. See the guide for a Codex planning prompt. Show estimated space and which folders cannot move. With separate approval, use the app's reviewed transfer and Mac confirmation. Check both recovery points, the external working folder and the original link. Keep another copy on a different drive. Do not move live databases, replace links by hand or upload repositories.

## Optional bulk image sources

Only on a separate explicit request, get a fresh draft from the owner's **Review ChatGPT sync** screen to identify the workspace code. Verify it with the check in SCAN-WITH-CODEX.md before any access. Stop if the workspace fails verification. For a local image-only task do not collect conversations. Confirm whether to link the generated image library, specific folders, or all currently linked desktop project folders. Use **Images → Add image folder** for individual folders. For all linked desktop project folders, review the exact set with the owner and confirm the current count. Check for changed folders and concurrent syncs before proceeding.

For an approved bulk link, use the verified scan_library.py with --workspace and only the approved options. The flag --link-generated-images links the local Codex generator folder. The option --link-project-images requires the approved count as its argument. Stop if a folder is unavailable or the set has changed. Report aggregate counts. Subsequent **Sync now** runs refresh linked sources. New folders require separate review.
