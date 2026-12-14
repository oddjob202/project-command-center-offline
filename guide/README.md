# Command Center for Mac

[Start](#1-start) · [Codex](#2-codex) · [Images](#3-images) · [ChatGPT](#4-chatgpt) · [Storage](#5-storage) · [Appearance](#appearance) · [App updates](#app-updates)

[Download the latest Mac ZIP](https://github.com/oddjob202/project-command-center-offline/releases/latest/download/project-command-center-mac.zip) and open **Visual Setup Guide.html** for the interactive version. Tap a numbered outline to highlight its instruction. Check off steps as you finish. Progress stays in your browser when local storage is available. Use **Enlarge example** for a closer look or **Outline color** to change the electric blue highlights. The screenshots below use a sample library.

## 1. Start

Choose a private folder outside cloud sync. For storage moves, start on a writable external APFS drive. Open the extracted folder in Codex and send the [setup prompt](../mac/SETUP-PROMPT.txt), or double-click **Launch.command** and leave Terminal open.

![Finder folder, Codex setup prompt and the three zero counters on the empty dashboard.](start.jpg)

## 2. Codex

Connect your drives and click **Sync now**. Check a familiar folder in Finder and a recent chat in **Conversations**. Folder links leave your files in place.

![Sync now in the toolbar, a sample folder in the sidebar and Open in Finder.](codex.jpg)

## 3. Images

For generated artwork, enter `~/.codex/generated_images` if it exists. Use **Choose folder…** for individual project folders or **Import ChatGPT ZIP** for images from an export.

![Add image folder, the generated images path and the Add folder button.](images.jpg)

## 4. ChatGPT

Verify the account and workspace in the signed-in desktop app. Check the destination before sending the Codex draft. Stop if verification fails. **Refresh results** shows how many chats have text. Access limits can leave gaps. **Import JSON** accepts extracted conversation files without a Codex scan.

![Review ChatGPT sync, the selected library, Open Codex and a report with 17 of 24 chats containing text.](chats.jpg)

## 5. Storage

Start with one eligible, idle Codex work folder. Save and close its files. Check the drive and free space before confirming. Keep the drive connected. In **Recovery**, verify both local backups. For supported Git projects, both preserve history and uncommitted files. Keep another copy on a separate drive. Chat history stays in place.

![Review a 4 GB move and check Before move and After move under Recovery.](storage.jpg)

## Appearance

Click the **Overview** banner. Pick artwork and a palette, or choose **Color only** for the [atom](atom.gif).

1. Open **Advanced colors**. Try **Black Cherry** at **50% backdrop brightness** with both saturation sliders at **100%**. The panels darken and the buttons stay red.
2. Choose **Save current** under **Favorites**. Name the look and click **Save favorite**. Select its thumbnail to restore it. The × removes only the saved copy.
3. Try **Preview** for 12 seconds. Switch on **Animate banner** to keep it playing. Motion starts off in a new library.

![Midnight Cherry saved with Moonlit Woodland, 50% backdrop brightness and both saturation sliders at 100%.](appearance.jpg)

### Day and night

Open **Advanced settings** in Appearance. Select a city on the map for **Real time**, choose **Cycle** to fit a day into 15 seconds to 24 hours, or use **Set time** to hold the light at sunset. Try Ember Coast in Brownsville, Texas. The app estimates daylight offline.

Favorites include the scene, colors, motion and time settings. They stay in the current library and are excluded from blank copies.

## App updates

Open **App updates** below the workspace name. Choose **Check now** or leave daily checks on. Save edits and finish any sync or storage move before installing. When a release is available, choose **Update to…** once. Keep the library drive connected through restart.

![The App updates window with the installed version, automatic check setting and Check now button.](updates.png)

**Testing a blank build?** Extract it into its own folder and open its **Launch.command**. Keep the new library unsynced to leave it empty. The installed Mac app still opens your original library.

[Back to Project Command Center](../README.md) · [Mac manual](../mac/README.md)
