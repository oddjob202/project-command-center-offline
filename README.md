# Project Command Center

Find the chat, folder and images behind a project in one place on your Mac. Each download opens with an empty library. You choose what to bring in.

**[Download the latest Mac ZIP](https://github.com/oddjob202/project-command-center-offline/releases/latest/download/project-command-center-mac.zip)** · [See the setup guide](guide/README.md) · [Releases](https://github.com/oddjob202/project-command-center-offline/releases)

[![The first setup screen highlights the folder to open, the Codex prompt and the three empty library counters.](guide/start.jpg)](guide/README.md)

## Start on your Mac

1. Unzip into a private folder outside cloud sync. If you plan to move Codex work folders off your Mac, put the whole library on a writable external APFS drive before launch.
2. Open **Visual Setup Guide.html**. It works offline. Choose **Copy prompt** and paste it into a new Codex chat in the extracted folder.
3. Check for three zeros on **Overview**. Use **Sync now** for local Codex work. [ChatGPT conversations](guide/README.md#4-chatgpt) and [images](guide/README.md#3-images) have separate setup steps.

<details>
<summary>Copy the same setup prompt here</summary>

```text
Read SETUP.md and set up this blank Command Center on my Mac. Help me choose a private location first. Use the Mac app if possible, otherwise the portable launcher. Verify the library is empty. Show me how to add Codex folders, generated images and conversations, and how to plan an external drive move with local Git backups. Ask before importing, linking or moving anything.
```

</details>

**Without Codex**, double-click **Launch.command** and leave Terminal open while you work in your browser. Both launch options need Python 3.9+ with SQLite FTS5. The [optional Mac app](mac/SETUP.md) also needs macOS 13+, Xcode Command Line Tools with Swift, code signing tools and a free port 8765.

## Keep your library private

The Mac server listens on `127.0.0.1`. The local database is unencrypted. ChatGPT scans use your signed-in desktop service. Keep the working folder, scan checkpoints, exports and backups private. Send friends the download link or use **Share** to make a fresh blank ZIP.

## Updates

**[v1.4.3](https://github.com/oddjob202/project-command-center-offline/releases/tag/v1.4.3)** adds [appearance favorites, brightness controls and day and night scenes](guide/README.md#appearance). Click the banner to try them. Motion starts off in new libraries.

**Already on v1.3.0?** Finish any sync or move, save your work and open **[App updates](guide/README.md#app-updates)**. Choose **Check now**, then **Update to 1.4.3**. Keep the drive connected while Command Center verifies the signed ZIP, backs up the app and database, and restarts at the same address.

**Coming from v1.2.0?** This first upgrade needs a [one-time manual step](https://github.com/oddjob202/project-command-center-offline/releases/tag/v1.3.0). Always unzip into a separate folder. Keep your original library intact.

[Original portable HTML edition · v1.0.0](https://github.com/oddjob202/project-command-center-offline/releases/download/v1.0.0/project-command-center-offline.zip) · [Mac manual](mac/README.md)
