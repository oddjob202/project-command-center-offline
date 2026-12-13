# From a blank Mac workspace to your project library

Choose a private, writable folder on your Mac before launching. Pick a location outside shared drives, synced folders and source repositories. The app keeps data beside the launcher and records absolute paths for images and linked folders.

## 1. Start the Mac edition

[Download the Mac ZIP](https://github.com/oddjob202/project-command-center-offline/releases/download/v1.1.1/project-command-center-mac.zip) and extract **Project Command Center for Mac**. Double-click **Launch.command**. Keep its Terminal window open. To use Safari or Firefox, paste the local address printed in Terminal into that browser. The port can change each time you start the app.

If the launcher reports a missing dependency, install Python 3.9 or later with SQLite FTS5 and reopen it. [Python for macOS](https://www.python.org/downloads/macos/) is one option. The launcher is a shell script. If macOS blocks it, review the downloaded source before running it. If you trust the copy, you can also open Terminal in the extracted folder and run `zsh Launch.command`.

The three counters start at zero. Click the title on the artwork to name the workspace. Click the artwork itself to change the background or palette. Choose **Color only** for the atom.

![Fresh install with the launch choices and an empty sidebar](guide/start.jpg)

## 2. Bring in conversations

### Scan without waiting for an export

1. Open **Scan with Codex → Copy scan prompt**. **View scan prompt** shows exactly what will be copied. The prompt contains no user names, folder locations, database paths or Python paths.
2. Select **Open Codex**. Start a local chat in the app folder it opens, paste the prompt and send it. If you open Codex manually, choose the folder containing this copy’s **Launch.command**. The folder determines which workspace receives the scan. The scan starts when Codex runs the instructions. No web login is needed inside Command Center.
3. Return to **Scan with Codex → Refresh results**. Compare the conversation total with the number **with text** for each source. Check both **Browse ChatGPT** and **Browse Codex**. Test a search for a phrase inside a known conversation.

![The Scan with Codex page with Copy scan prompt, Open Codex, Refresh results and workspace links](guide/scan.jpg)

Codex can index local sessions and archives listed by its supported local index. A compatible signed-in desktop connection is needed for ChatGPT history. Project conversations are included to the extent the connection returns them. A scan can miss inaccessible chats, voice-only content, attachments and parts of long messages. A compressed Codex archive may need `zstd`. A title can appear before its messages do. If reads hit a rate limit, wait and resend the same prompt later to use the local checkpoint. The report describes the latest scan for each source. Manual JSON imports appear under **Conversations**.

### Import from a ChatGPT export

Follow [OpenAI’s export instructions](https://help.openai.com/en/articles/7260999-exporting-your-chatgpt-history-and-data) if your account supports exports. Keep the original ZIP for the image step. Extract the export and choose **Import JSON**. Select the conversation JSON files together, for example `conversations.json` or numbered parts. A single conversation object with a messages list or mapping also works. The limit is 64 MiB per JSON file. The importer uses the selected conversation branch and matches existing IDs so you can keep your filing.

## 3. Build a project structure

A conversation scan brings in chats. Your local project cards, notes, folder links and filing choices are separate.

| What you want | Where to click |
| --- | --- |
| A project card | **Projects → New project**. Give it a distinctive name and objective. For a subproject, choose a **Parent project**. |
| An existing Mac folder | **+** beside **Codex folders → Choose folder…**. Select the directory where your project already lives. Its files stay in place. |
| A repository link | Open the folder, enter its GitHub repository URL and select **Save link**. Linking does not push your work or grant access. |
| A backlog, decision or report | Open a project. Use **Edit project details** for status and next action or **Add record** for notes. |
| A chat filed under a project | Open **Inbox**. Approve a match, drop the chat on a project, or open the chat, choose a project and select **Save assignment**. |

The example below uses three sample chats. A project named Harbor Atlas matches the first title. The two other chats stay unfiled. Suggestions use local name matching and always wait for approval.

![A sample Inbox with one project suggestion and the Approve button](guide/inbox.jpg)

Open **Conversations** for **List** or **Icons**, sources, sorting and **Date created** filters. Open a Codex thread to use **Open in Codex** when the original session and desktop app are available.

## 4. Add images separately

- For ChatGPT images, choose **Images → Import ChatGPT ZIP** and select your original export ZIP. The app copies supported raster images into the local data folder and skips identical ZIP images on reimport. Exports may contain uploads as well as generated images. Allow enough free space for the ZIP and extracted images.
- For Codex images, choose **Images → Add image folder → Enter a folder path** and enter `~/.codex/generated_images` if that directory exists. You can also choose a specific image folder. Use **Refresh images** when its contents change.
- Scroll to see more, select images and assign an album or project.

## 5. Check your work and keep it private

Open a project and verify an assigned conversation. Stop the server with **Control-C** in its Terminal window. Reopen the same **Launch.command** and check the item again.

Back up the whole local folder while the server is stopped. Keep linked originals at their existing locations. A fresh download creates a different workspace. A new scan cannot reconstruct your manual assignments, notes, albums or custom settings. Keep your original installation until you have verified your backup.

Command Center stores an unencrypted SQLite database, image copies, thumbnails and scan progress under `data/`. Local software with access to your Mac may be able to read it. Redaction of common credential formats is best effort. Only import files you intend to keep. Keep your populated folder and any local paths out of public issues. Share a fresh release link.
