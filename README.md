# Project Command Center

Keep project notes, ChatGPT conversations, Codex threads and images together on your own computer. Each download starts empty.

**[Download for Mac](https://github.com/oddjob202/project-command-center-offline/releases/download/v1.1.1/project-command-center-mac.zip)** · [Illustrated setup guide](mac/README.md) · [All downloads](https://github.com/oddjob202/project-command-center-offline/releases)

![A fresh Mac workspace with Scan with Codex, Import JSON and New project](mac/guide/start.jpg)

### Which edition should I use?

| | [Mac app](https://github.com/oddjob202/project-command-center-offline/releases/download/v1.1.1/project-command-center-mac.zip) | [Portable HTML](https://github.com/oddjob202/project-command-center-offline/releases/download/v1.0.0/project-command-center-offline.zip) |
| --- | --- | --- |
| Open | Unzip and double-click **Launch.command** | Unzip and open **Project Command Center - Share.html** |
| Conversations | Scan with a compatible signed-in Codex app or import JSON | Import a ChatGPT export or paste a chat |
| Images | ChatGPT export ZIP or local image folders | ChatGPT export ZIP |
| Local project folders | Link existing folders, open in Finder or Codex | Browser-only workspace |
| Save | Automatic, in a local SQLite database and data folder | Use **Save vault** and keep the password |

### Set up a Mac

1. [Download the Mac ZIP](https://github.com/oddjob202/project-command-center-offline/releases/download/v1.1.1/project-command-center-mac.zip). Extract it into a private local folder. Open **Launch.command** and leave Terminal running. The launcher checks for Python 3.9+ with SQLite FTS5 and opens the app in your browser.
2. Choose **Scan with Codex**, click **Copy scan prompt**, then **Open Codex**. Send the prompt in a local chat in the app folder that opens. Return and click **Refresh results**. You can also use **Import JSON** with extracted ChatGPT conversation files.
3. Choose **Projects → New project**, then file chats in **Inbox**. Use **+** beside **Codex folders** for your existing directories. Open **Images** for ZIP imports and local image folders.

The [illustrated guide](mac/README.md) covers the difference between a scan and an export, missing text, artwork, backup and restart.

### Privacy

The local Mac server listens on 127.0.0.1. A Codex-assisted scan uses the signed-in desktop service and depends on the history it can access. Manual import works without giving Codex access. The Mac database is unencrypted. Keep the app folder, scan checkpoints, exports and backups private. Send friends the fresh download link.

### Development

The Mac source is under [mac](mac/). Run `PYTHONPATH=mac python3 -B -m unittest discover -s tests` from the repository root on macOS. Run `python3 -B tools/package_mac.py` to build a fresh ZIP from an explicit list of public files. The portable HTML download is the original v1.0.0 build.
