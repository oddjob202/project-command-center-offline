# From a blank Mac workspace to your project library

Choose a private, writable folder on your Mac before launching. Pick a location outside shared drives, synced folders and source repositories. The app keeps data beside the launcher and records absolute paths for images and linked folders.

[Open the illustrated Mac guide](static/guide.html) from your downloaded folder or use **Storage → Visual guide** in the running app.

## 1. Start the Mac edition

### Installed Command Center app

Open **Command Center** in the Dock or in your Applications folder. The atom icon opens one window for the library this app was built for. The launcher checks the drive and waits if it is disconnected. If the library identity changes or another program occupies port 8765, the launcher stops at a warning. Reconnect the original drive and choose **Try Again**. Keep the original library folder and database together.

Use the menu bar atom to open the window, open [the local website](http://127.0.0.1:8765/), sync locally, check **Storage Manager**, or open **Settings**. The website runs on this Mac while Command Center is running. **Start at Login** is off by default. Enabling it starts the app quietly at sign-in and leaves the hourly ChatGPT schedule unchanged. Closing the window keeps the menu and website running. Press **Command-Q** to stop the app before ejecting the drive.

Each library saves its last page, search, filters, and reading position locally. The app and browser share this position. A link to a specific page takes priority. Save edits before quitting. Unsubmitted forms, selections and reviews are temporary. Reopening never sends a draft, moves a chat or repeats a sync.

### Portable edition or another library

If the installed app is bound to this library, its original **Launch.command** shortcut also opens that app. The following browser instructions apply to independent copies.

Extract the blank Mac ZIP. Open **Visual Setup Guide.html** before first launch. To use Storage Manager for external transfers later, place the complete folder on a private, writable external APFS drive now. For guided setup, open the folder in Codex and paste **SETUP-PROMPT.txt** in a new chat. Codex can follow [SETUP.md](SETUP.md) to build the Mac app on that computer.

For the portable version, keep the folder in its permanent location. Double-click **Launch.command**. Keep its Terminal window open. To use Safari or Firefox, paste the local address printed in Terminal into that browser. The port can change each time you start the app.

If the launcher reports a missing dependency, install Python 3.9 or later with SQLite FTS5 and reopen it. [Python for macOS](https://www.python.org/downloads/macos/) is one option. The launcher is a shell script. If macOS blocks it, review the downloaded source before running it. If you trust the copy, you can also open Terminal in the extracted folder and run `zsh Launch.command`.

The three counters start at zero. Click the title on the artwork to name the workspace. Click the artwork itself to change the background or palette. Choose **Color only** for the atom. You can mix any of the eight scenes with any palette.

Open **Advanced colors** to adjust the palette. Lower **Backdrop brightness** to darken the background, sidebar and panels while keeping the accents and banner artwork intact. For a deeper Black Cherry, try 50% brightness with both saturation sliders at 100%. At 0% brightness the panels go black, with colored outlines still visible.

Use **Backdrop saturation** for panels and backgrounds and **Accent saturation** for buttons and links. Both run from gray (0%) through the original colors (100%) to vivid (200%). Choose a swatch, use a color picker or enter a six-digit hex value. Changes preview live and save locally. The preview limits very bright backgrounds for legibility. Choosing another palette keeps your custom accent. **Reset colors** restores the palette colors and all three sliders while keeping your artwork and motion.

Under **Favorites**, click **Save current**, give the look a name and choose **Save favorite**. Click a saved thumbnail to restore its artwork, palette, custom colors, sliders, day and night settings and motion. Editing the active look leaves the saved copy intact. To remove one, click its **×** and confirm. Favorites stay in this library and are excluded from blank copies.

![Fresh install with the launch choices and an empty sidebar](guide/start.jpg)

### Day and night

Click the banner to open **Appearance**. Animation starts off in new libraries. **Preview** plays the selected scene for 12 seconds without saving. Press **Stop preview** or **Done** to stop it sooner. Turn on **Animate banner** to keep the motion. Switching it off pauses a cycle at its current time.

Open **Advanced settings**. Choose one of 20 cities on the map or in the list. **Real time** starts with Brownsville, Texas. Daylight estimates use the selected city’s date, time zone and sun position, calculated offline. No device location is requested.

- **Cycle** fits one day into 15 seconds to 24 hours. Adjust **One day lasts** to change the pace.
- **Set time** holds the scene at a time you choose. Drag the curve or use a shortcut for dawn, noon, sunset or night.
- **Scene motion** and **Animate banner** control the same saved setting. **Original artwork** restores the unlit painting. Select a time mode to resume.

Changes save to this library. Reload another open window to see them there.

### App updates and independent test copies

**App updates** shows the installed version. Command Center checks the public GitHub release on first launch and daily while running. The request includes the app version. Your chats, files, workspace ID and account details stay on this Mac. You can turn off automatic checks or choose **Check now**. For offline startup, set `CC_NO_UPDATE_CHECK=1` before launching.

Save edits and finish any sync or storage operation. Click **Update to…** once. Command Center verifies the signed download, backs up the app files and database, tests the new code on a separate database copy, and restarts at the same address. Keep the drive connected. An interrupted installation rolls back on launch. Local edits to managed files or an incompatible package stop installation.

Keep the private backups in `.cc-updates` beside **Launch.command**. In Finder, press **Command-Shift-.** to show hidden files. Each release folder contains `previous` and `workspace.sqlite3`. Linked originals and storage recovery archives stay in place. Keep an independent backup of the drive. The updater covers this folder’s app files. A separate installed Mac launcher or a release that changes the package layout needs a manual upgrade.

For a blank test, extract the [Mac ZIP](https://github.com/oddjob202/project-command-center-offline/releases/latest) to its own private folder. Open its **Launch.command** and use the separate address it prints. Skip installing another Dock app. Keep the test unsynced to leave it blank. Both copies run under the same Mac account and can access the same folders if you select them. Updates apply to the copy you launched.

### Open from the Dock

Drag **Launch.command** from the library folder in Finder to the files side of the Dock divider, beside the Trash. Leave the original file in its folder. [See where to place the shortcut](static/guide.html#dock).

After a restart, connect the library drive if needed. Click the Dock shortcut once and keep Terminal open. Use the browser tab that opens each time. The library keeps your saved chats, projects and scan progress across shutdowns. [See the shutdown and restart steps](static/guide.html#backup).

### Manage Codex work folders

Open **Storage** in the sidebar or **Storage Manager** in the Mac menu bar. The two drive cards show free space. **Storage breakdown** separates Codex application data, caches, local work folders and this library. Use **Library settings** to reach the original library controls. The manager inspects file metadata and known chat references. It does not need a ChatGPT sync.

1. Connect the external APFS drive that contains the library. Save your work and close terminals and apps using the folders you want to move. Choose **Refresh** for a new measurement.
2. Use **Show** to inspect a dated folder in Finder. Select idle folders individually or use the size shortcut. It starts with the largest eligible folders. A chat reference means Codex recorded a working location there. That chat can still need other files.
3. Choose **Review move**. Check the dates, drive and required free space. Allow roughly three times the selected size plus 1 GB on the external drive for the working files, two independent backups and a safety margin. Confirm in macOS to start. Cancel either step to leave the originals alone.
4. Keep the Mac awake and the drive connected. For each folder, Command Center saves a verified file backup before the move and another after it. It compares SHA-256 file hashes and Mac metadata and checks that the original location links to the external working folder. A failed check stops the batch. Previously completed folders stay on the drive.
5. Choose **Refresh**, check the free space, and open a related project. APFS shared blocks and snapshots can affect how much space becomes available. Keep the external drive connected while using moved projects. The manager leaves the ChatGPT account, Codex databases and chat history in place.

Folders in use, linked projects, folders with hard links across dates, and folders already split between drives stay out of automatic selection. The external location is **Command Center Storage → Codex Workspaces** on the library drive. Avoid renaming that drive or the moved folders. If a drive goes offline or a transfer is interrupted, reconnect it and inspect the affected folder before trying another move. An incomplete copy or a retained original may still exist. The private transfer journal in the library's data folder records the last phase of each move.

The storage breakdown also reports retained originals when present. During a supervised recovery, files with matching content but changed macOS copy tags can keep their original versions on the Mac, in a private `.retained-originals` folder inside the Codex work directory. The journal records the retained paths by transfer. No security tags are removed.

### Restore a moved folder

Open **Storage → Recovery**. Under **Recovery points**, check the folder, timestamp and size. **Before move** and **After move** are separate copies from the time of the move. Later edits do not update them. All three copies share the external library drive. **Keep a private backup on another drive** in case this one fails.

1. Save your changes, close tools using the folder and make room on the Mac for the restored files. Keep the library drive connected.
2. Filter by **Ready to restore** and choose **Restore…** beside the copy you want. Check **Review restore**, select **Restore to Mac**, then confirm in macOS.
3. Open the project at its original location on the Mac. A verified local folder replaces the link. Command Center keeps the external working files separately, including newer edits. Choose **Show saved files** to inspect them and bring over any changes you want to keep.

An older move marked **History only** predates automatic backups. When available, **Back up now → Create backup** saves the current external files after confirmation in macOS. This creates a **Current backup** and cannot reconstruct earlier versions. If an operation stops or a copy is unavailable, choose **Refresh**, check **Needs attention**, and keep any remaining copies intact. A move record alone cannot restore files.

**Git projects.** Each backup includes the working files, untracked and ignored files, and the complete self-contained `.git` directory. A private record saves the current commit or unborn branch, branch reference when present and a digest of the Git index when present. Command Center never stages, commits or uploads files. Linked worktrees, external object stores and other unsupported Git layouts stop the operation for review. Keep backups private because ignored files and repository history can contain sensitive information.

### Choose where to save a separate library

Your current library saves to **data/workspace.sqlite3** inside its own folder. **Storage → Show in Finder** selects that file. Keep the entire folder together. If you already like the location, continue to the next step.

Already have a library? Click **Storage → Open existing library…**. Select the folder containing **Launch.command** and **data** on your Mac or external drive. The library opens in this tab without copying its contents. Check **Current library → Full location** to see where changes will go. Other tabs stay with their own libraries. Keep the original Terminal window open while using these tabs. After a restart, choose the folder again or double-click its own **Launch.command**.

To share the current local version, click **Share** at the top of any page. Command Center builds and verifies a blank Mac ZIP in the running app’s **Share** folder. Identical versions use the same file. Choose **Show in Finder** or **Download ZIP**, then **Copy prompt**. Send just the ZIP and the setup prompt. Ask your friend to extract it, read **Visual Setup Guide.html**, and paste the prompt into Codex with that folder open. The archive contains fresh empty starter files and local Mac build sources. Your installed app, database, conversations, image library, backups, linked folders and Git history stay private. Share does not publish or send anything.

To start a separate library, click **Storage**, enter a **Library name**, select **Choose folder…**, and choose a parent folder in Finder. Use a private local folder outside cloud sync. Review the destination and click **Create library**. The app creates a fresh folder with its own launcher, clean app files and empty database. An existing name is never overwritten.

Click **Switch and review sync** to open the new library in this tab. You can also double-click the highlighted **Launch.command** to open it separately. Creating a library from Storage alone leaves this tab on the original library. After restarting your Mac, use the same launcher again. You can close the browser tab without losing saved data.

## 2. Bring in conversations

### Use Sync now

Click **Sync now** to update the library open in this tab. Command Center checks its location and database before reading local history. The button refreshes Codex sessions and archives, local Codex project folders, conversation assignments, and the image sources you linked. You can keep working during the scan. The status message shows the results and flags unavailable sources. Repeating the scan keeps manual filing and album choices.

Use **Storage → Current library** to check the destination or **Open existing library…** to switch. If a drive is missing or a library has been replaced, reopen the intended library before trying again. The button does not turn on an hourly schedule.

### Add ChatGPT history separately

ChatGPT uses the account and workspace currently signed in to the desktop app. Check both there before combining its chats with this library. Command Center cannot display that account’s email address.

1. Click **View scan results → Review ChatGPT sync**. Check the destination. You can switch libraries here or create a separate one.
2. Click **Open Codex** to open a draft. Press **Send** in Codex when you are ready. Opening a draft alone does not start a scan.
3. Return to **View scan results**. The report updates automatically. **Refresh results** reads the saved report immediately without starting a scan.

Command Center supplies the folder separately through the [Codex desktop link](https://learn.chatgpt.com/docs/app/commands#chats). A short workspace code in the draft links the scan to this copy without including personal paths. Leave it as written. If the draft is blank, select **Copy scan prompt** and paste it with **⌘V**. If verification fails, return to the workspace you want and click **Open Codex** again. Use a fresh draft after moving or copying the app or replacing the database.

![The Scan results page with conversation coverage, scan options and workspace links](guide/scan.jpg)

Codex can index local sessions and archives listed by its supported local index. A compatible signed-in desktop connection is needed for ChatGPT history. Project conversations are included to the extent the connection returns them. A scan can miss inaccessible chats, voice-only content, attachments and parts of long messages. A compressed Codex archive may need `zstd`. A title can appear before its messages do. The report describes the latest scan for each source. Manual JSON imports appear under **Conversations**.

### Hourly sync

When you enable an hourly automation in Codex for this library, Codex runs the same verified scanner in the background. Keep the Mac awake, Codex open and signed in, and the library drive connected. The Command Center browser tab can be closed. Manage the schedule in Codex. A new library or copied installation does not inherit the schedule. If the folder or database changes, use **View scan results → Review ChatGPT sync → Open Codex** in the intended library to get a fresh verified draft and update the automation.

The scanner checks active and archived ChatGPT chats together, starting with the most recent activity. It skips unchanged completed chats and continues through older ones. A rate limit pauses the scan until the next run. A long chat can resume from a saved page if the connector still accepts that page and the chat is unchanged. Previously saved text stays searchable while an update is pending. The scanner also refreshes the local Codex index. Once caught up, it keeps checking for changes each hour.

**View scan results** shows the last run, the number of chats refreshed and any remaining gaps. The page checks for updates automatically. **Refresh results** reads the local report immediately. **Sync now** updates the local sources independently of the schedule. Only one collector can work on a library at a time.

### Import from a ChatGPT export

Follow [OpenAI’s export instructions](https://help.openai.com/en/articles/7260999-exporting-your-chatgpt-history-and-data) if your account supports exports. Keep the original ZIP for the image step. Extract the export and choose **Import JSON**. Select the conversation JSON files together, for example `conversations.json` or numbered parts. A single conversation object with a messages list or mapping also works. The limit is 64 MiB per JSON file. The importer uses the selected conversation branch and matches existing IDs so you can keep your filing.

### Find your saved chats

With chats and no local projects, **Overview** shows totals for **Conversations**, **ChatGPT** and **Codex**. Each opens its list. Choose a recent title to read it or **View all** for the full library, including scan requests. Totals include titles still waiting for message text. Once you create a project, the counters switch to **Projects**, **Conversations** and **Unfiled**. [See the illustrated Overview](static/guide.html#overview).

## 3. Build a project structure

**Codex folders** reflects local projects imported from the Codex desktop sidebar. A full manual or scheduled scan imports these links after refreshing conversations. To refresh only the folder links, use a verified scan draft in Codex and request just the Codex desktop folders. Pick a folder to open **View project** or **Assigned conversations**. You can also open **Projects** and follow a project’s folder link. Files stay where they are.

Command Center uses the desktop project ID and existing folder links. For imported Codex chats without a desktop project ID it accepts an exact match to a project’s working folder. It preserves your manual filing, including chats you move back to Inbox, and leaves other chats unfiled. It never merges projects just because their titles match. Moving or removing a project in Codex does not delete its older local links or files. ChatGPT project membership is a separate operation described below.

[See the illustrated steps for projects and folders](static/guide.html#organize) or choose **View scan results → After the scan → Visual guide to projects and folders**.

### Discover projects automatically

Select **Discover projects** on Overview, Projects or Inbox. The preview runs entirely on this Mac. It looks for repeated title phrases, project and folder names, and matches in the first 8,000 characters of saved chat text. It checks direct subfolders of the configured projects directory and available working directories for imported, unfiled Codex chats. It skips dated Codex scratch directories. No file contents are read from suggested folders. These are local suggestions and may differ from the original ChatGPT groups.

1. Choose **Add folder…** to include another folder in the preview. You can also include its direct subfolders. Do this before selecting matches because rebuilding the preview clears unsaved edits.
2. Find a suggestion and review its evidence. Open a chat title in a new tab to check it. **Title only** means message text is unavailable. Rename proposed projects or change their parent. Existing projects keep their names and parents.
3. Select individual chats or use **Select all** for one group. Check each folder link separately. You can review multiple groups in one batch.
4. Choose **Review selection**. A selected child also includes any new parents it needs. Check the list, then choose **Approve and save** or **Back to review**.

Approved chats leave Inbox and keep their original messages. Folder links appear under Codex folders and on the project. Original files stay where they are. Already filed chats are excluded. If a new sync or another tab changes the review, refresh suggestions and review again. Leaving this page discards the draft.

### Link an existing ChatGPT project

Open **Projects → ChatGPT projects** or click **ChatGPT projects** inside a local project. [See the illustrated steps](static/guide.html#chatgpt).

1. Choose a local project. If you need a new ChatGPT project, create it first in ChatGPT using the same account as Codex.
2. Select **Refresh with Codex** and send the prepared draft in Codex. When it finishes, choose **Reload list**. This separate check saves ChatGPT project names, identifiers and membership in your local database. Use **View scan results → Review ChatGPT sync** for new ChatGPT chats and message text.
3. Check the name and select **Link projects**. A link pairs two projects on this Mac. You control each subsequent change.
4. **File locally** assigns selected Inbox copies. **Move to ChatGPT project** lets you review existing ChatGPT chats filed locally that have no ChatGPT project. Check project access and the listed chats before using **Prepare move in Codex**. Sending that draft in Codex authorizes real moves in ChatGPT. Afterward choose **Reload list** to check the result.

Each draft covers up to 50 chats, expires after 30 minutes and works once. A new project refresh invalidates pending move drafts. Cancel an unsent draft here or use **Manage link → Unlink projects** to disconnect the pair. Unlinking leaves chat assignments intact. If any move is unconfirmed, refresh first. There is no automatic two-way sync. Projects that disappear or change names require review. This workflow uses the standard library database and the signed-in Codex desktop connector. Codex threads, notes, folders and files stay local.

### File a chat by hand

For a first project, choose **Projects → New project**, enter a name and click **Create project**. Open a chat in **Inbox**, pick the project under **Project assignment**, then click **Save assignment**. On **Overview**, **Unfiled** drops by one and **Conversations** stays the same. Linking a Mac folder is optional and independent of filing chats.

| What you want | Where to click |
| --- | --- |
| A project card | **Projects → New project**. Give it a distinctive name and an optional objective. For a subproject, choose a **Parent project**. |
| An existing Mac folder | Click **+** beside **Codex folders**. Under **Use an existing folder**, click **Choose folder…**. Select the directory where your project already lives. Its files stay in place. |
| A repository link | Open the folder, enter its GitHub repository URL and select **Save link**. Linking does not push your work or grant access. |
| A backlog, decision or report | Open a project. Use **Edit project details** for status and next action or **Add record** for notes. |
| A chat filed under a project | Open **Inbox**. Approve a match, drop the chat on a project, or open the chat, choose a project and select **Save assignment**. |

The example below uses three sample chats. A project named Harbor Atlas matches the first title. The two other chats stay unfiled. Suggestions use local name matching and always wait for approval.

![A sample Inbox with one project suggestion and the Approve button](guide/inbox.jpg)

Open **Conversations** for **List** or **Icons**, sources, sorting and **Date created** filters. Open a Codex thread to use **Open in Codex** when the original session and desktop app are available.

## 4. Browse and sync images

**Images** shows the local gallery. A full scan, **Refresh images** and a fresh launch check previously linked desktop sources. Codex-generated images can inherit a project from the matching Codex conversation. Images inside linked project folders are filed with that project. You can change the assignment or set an album in the gallery.

Linked files stay in their original folders. A file in two locations appears in each so both project links remain available. A disconnected or replaced folder is unavailable until the original is accessible again. A new desktop project is not automatically included in the image scan. Hidden folders, symbolic links, dependency folders and this app’s data and previews are skipped.

- For ChatGPT images, choose **Images → Import ChatGPT ZIP** and select your original export ZIP. The app copies supported raster images into the local data folder and skips identical ZIP images on reimport. Exports may contain uploads as well as generated images. Allow enough free space for the ZIP and extracted images.
- For Codex images, choose **Images → Add image folder → Enter a folder path** and enter `~/.codex/generated_images` if that directory exists. You can also choose a specific image folder. Use **Refresh images** when its contents change.
- Scroll to see more, select images and assign an album or project.

## 5. Check your work and keep it private

Open a project and verify an assigned conversation. Quit the installed app with **Command-Q** or stop the portable server with **Control-C** in its Terminal window. Reopen the same app or **Launch.command** and check the item again.

Back up the whole local folder while the server is stopped. Keep linked originals at their existing locations. A fresh download creates a different workspace. A new scan cannot reconstruct your manual assignments, notes, albums or custom settings. Keep your original installation until you have verified your backup.

Command Center stores an unencrypted SQLite database, image copies, thumbnails and scan progress under `data/`. Local software with access to your Mac may be able to read it. Redaction of common credential formats is best effort. Only import files you intend to keep. Keep your populated folder and any local paths out of public issues. Use **Share** to generate a blank copy.
