import AppKit
import Carbon.HIToolbox
import ServiceManagement
import WebKit

private let appName = "Command Center"

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, NSMenuDelegate, WKNavigationDelegate, WKUIDelegate {
    let service = LibraryService()
    private let menu = NSMenu()
    private var bar: NSStatusItem!
    private var connection: NSMenuItem!
    private var counts: NSMenuItem!
    private var libraryCounts: NSMenuItem!
    private var webItem: NSMenuItem!
    private var syncItem: NSMenuItem!
    private var storageItem: NSMenuItem!
    private var loginItem: NSMenuItem!
    private var window: NSWindow!
    private var settings: NSWindow?
    private var loginCheck: NSButton?
    private var loginHelp: NSTextField?
    private var loginApproval: NSButton?
    private var web: WKWebView?
    private var pageReady = false
    private var syncing = false
    private var quitting = false
    private var finishedLaunching = false
    private var quietly = false
    private var pendingStorage = false

    func applicationWillFinishLaunching(_ notification: Notification) {
        // Relaunch only on the verified root URL. macOS window restoration
        // must not supply an old port, a transient library key, or a review.
        UserDefaults.standard.set(false, forKey: "NSQuitAlwaysKeepsWindows")
        quietly = isLoginLaunch()
    }

    private func isLoginLaunch() -> Bool {
        let event = NSAppleEventManager.shared().currentAppleEvent
        let login = AEKeyword(keyAELaunchedAsLogInItem)
        return event?.paramDescriptor(forKeyword: AEKeyword(keyAEPropData))?.enumCodeValue == login
            || event?.paramDescriptor(forKeyword: login) != nil
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        quietly = quietly || isLoginLaunch()
        buildMenus()
        let frame = NSRect(x: 0, y: 0, width: 1240, height: 810)
        window = NSWindow(contentRect: frame, styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = appName
        window.isReleasedWhenClosed = false
        window.isRestorable = false
        window.delegate = self
        window.contentMinSize = NSSize(width: 420, height: 440)
        window.center()
        window.setFrameAutosaveName("CommandCenterMain")
        service.onState = { [weak self] state in self?.display(state) }
        service.onCounts = { [weak self] chats, projects, images in
            self?.counts.title = "\(chats.formatted()) conversations"
            self?.libraryCounts.title = "\(projects.formatted()) projects · \(images.formatted()) images"
            self?.libraryCounts.isHidden = false
        }
        service.start()
        finishedLaunching = true
        if !quietly { showWindow() }
    }

    func applicationShouldOpenUntitledFile(_ sender: NSApplication) -> Bool { false }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if finishedLaunching { showWindow() }
        return false
    }

    @objc func showWindow() {
        if service.isReady && web == nil { loadWorkspace() }
        if window.isMiniaturized { window.deminiaturize(nil) }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        service.refreshCounts()
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if sender === window {
            savePlace {}
            sender.orderOut(nil)
            return false
        }
        return true
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard !quitting else { return .terminateLater }
        guard web != nil && pageReady else { return .terminateNow }
        quitting = true
        savePlace { sender.reply(toApplicationShouldTerminate: true) }
        return .terminateLater
    }

    func applicationWillTerminate(_ notification: Notification) { service.stop() }

    private func savePlace(_ done: @escaping () -> Void) {
        guard pageReady, let web else { done(); return }
        var completed = false
        let finish = {
            if !completed { completed = true; done() }
        }
        web.callAsyncJavaScript("return await window.saveCommandCenterView?.()", arguments: [:],
                                in: nil, in: .page) { _ in finish() }
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.3) { finish() }
    }

    private func display(_ state: LibraryService.State) {
        if state != .ready {
            web?.stopLoading()
            web?.navigationDelegate = nil
            web?.uiDelegate = nil
            web = nil
            pageReady = false
            syncing = false
            counts.title = "Library totals unavailable"
            libraryCounts.isHidden = true
        }
        switch state {
        case .ready:
            connection.title = "Library connected"
            connection.image = NSImage(systemSymbolName: "checkmark.circle.fill", accessibilityDescription: nil)?
                .withSymbolConfiguration(.init(paletteColors: [.systemGreen]))
            if window.isVisible || pendingStorage { loadWorkspace() }
        case .waiting:
            connection.title = "Waiting for library drive"
            showMessage(connection.title, "Connect the drive that holds your library. Command Center will check it and reopen automatically.")
        case .starting:
            connection.title = "Checking library…"
            showMessage(connection.title, "Opening your saved workspace on this Mac.", retry: false)
        case .failed(let message):
            connection.title = "Library unavailable"
            showMessage(connection.title, message)
        }
        if state != .ready { connection.image = NSImage(systemSymbolName: "externaldrive", accessibilityDescription: nil) }
        bar.button?.toolTip = "\(appName) · \(connection.title)"
        updateMenu()
    }

    private func showMessage(_ title: String, _ explanation: String, retry: Bool = true) {
        let panel = NSView()
        let icon = NSImageView(image: NSApp.applicationIconImage)
        icon.imageScaling = .scaleProportionallyUpOrDown
        icon.widthAnchor.constraint(equalToConstant: 96).isActive = true
        icon.heightAnchor.constraint(equalToConstant: 96).isActive = true
        let heading = NSTextField(labelWithString: title)
        heading.font = .systemFont(ofSize: 23, weight: .semibold)
        let hint = NSTextField(wrappingLabelWithString: explanation)
        hint.textColor = .secondaryLabelColor
        hint.alignment = .center
        hint.preferredMaxLayoutWidth = 344
        let stack = NSStackView(views: [icon, heading, hint])
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 14
        if retry {
            let button = NSButton(title: "Try Again", target: self, action: #selector(retryLaunch))
            button.keyEquivalent = "\r"
            stack.addArrangedSubview(button)
        } else {
            let spinner = NSProgressIndicator()
            spinner.style = .spinning
            spinner.controlSize = .small
            spinner.startAnimation(nil)
            stack.addArrangedSubview(spinner)
        }
        stack.translatesAutoresizingMaskIntoConstraints = false
        panel.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.centerXAnchor.constraint(equalTo: panel.centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: panel.centerYAnchor),
            hint.widthAnchor.constraint(equalToConstant: 344)
        ])
        window.contentView = panel
    }

    @objc private func retryLaunch() {
        if service.isReady { loadWorkspace() }
        service.retry()
    }

    private func loadWorkspace() {
        guard service.isReady, !quitting else { return }
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        let view = WKWebView(frame: .zero, configuration: config)
        view.navigationDelegate = self
        view.uiDelegate = self
        view.allowsBackForwardNavigationGestures = true
        view.underPageBackgroundColor = NSColor(calibratedRed: 0.106, green: 0.133, blue: 0.176, alpha: 1)
        web = view
        pageReady = false
        window.contentView = view
        view.load(URLRequest(url: service.baseURL, cachePolicy: .reloadIgnoringLocalCacheData))
    }

    private func local(_ url: URL) -> Bool {
        url.scheme == service.baseURL.scheme && url.host == service.baseURL.host &&
        url.port == service.baseURL.port && url.user == nil && url.password == nil
    }

    func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard view === web, service.isReady, let url = action.request.url else {
            decisionHandler(.cancel); return
        }
        // Keep the embedded site on its verified loopback origin. Open help,
        // full-size images, and deliberate external links in the user's browser.
        if local(url) && action.targetFrame?.isMainFrame == true && url.path == "/" {
            decisionHandler(.allow)
        } else {
            decisionHandler(.cancel)
            if action.navigationType == .linkActivated && (local(url) || url.scheme == "https") {
                NSWorkspace.shared.open(url)
            }
        }
    }

    func webView(_ view: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        pageReady = false
        updateMenu()
    }

    func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
        guard view === web else { return }
        pageReady = true
        updateMenu()
        if pendingStorage { showStorage() }
    }

    private func pageFailed(_ view: WKWebView, error: Error? = nil) {
        guard view === web, (error as NSError?)?.code != NSURLErrorCancelled else { return }
        pageReady = false
        web = nil
        syncing = false
        updateMenu()
        showMessage("Couldn’t load the workspace", "Your saved library stays on the drive. Retry to reconnect to the local site.")
        service.retry()
    }

    func webView(_ v: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError e: Error) {
        pageFailed(v, error: e)
    }
    func webView(_ v: WKWebView, didFail n: WKNavigation!, withError e: Error) { pageFailed(v, error: e) }
    func webViewWebContentProcessDidTerminate(_ view: WKWebView) { pageFailed(view) }

    func webView(_ v: WKWebView, runOpenPanelWith p: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = p.allowsDirectories
        panel.allowsMultipleSelection = p.allowsMultipleSelection
        panel.beginSheetModal(for: window) { response in completionHandler(response == .OK ? panel.urls : nil) }
    }

    func webView(_ v: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "Continue")
        alert.addButton(withTitle: "Cancel").keyEquivalent = "\u{1b}"
        alert.beginSheetModal(for: window) { result in completionHandler(result == .alertFirstButtonReturn) }
    }

    @discardableResult
    private func item(_ menu: NSMenu, _ title: String, _ action: Selector? = nil,
                      key: String = "", responder: Bool = false) -> NSMenuItem {
        let entry = NSMenuItem(title: title, action: action, keyEquivalent: key)
        entry.target = responder ? nil : self
        entry.isEnabled = action != nil
        menu.addItem(entry)
        return entry
    }

    private func buildMenus() {
        let main = NSMenu()
        func group(_ title: String) -> NSMenu {
            let sub = NSMenu(title: title)
            let entry = NSMenuItem()
            entry.submenu = sub
            main.addItem(entry)
            return sub
        }
        let app = group(appName)
        item(app, "About Command Center", #selector(NSApplication.orderFrontStandardAboutPanel(_:)), responder: true)
        app.addItem(.separator())
        item(app, "Settings…", #selector(showSettings), key: ",")
        app.addItem(.separator())
        item(app, "Hide Command Center", #selector(NSApplication.hide(_:)), key: "h", responder: true)
        item(app, "Quit Command Center", #selector(quit), key: "q")
        let edit = group("Edit")
        for (name, key, method) in [("Undo", "z", "undo:"), ("Redo", "Z", "redo:"), ("Cut", "x", "cut:"),
                                    ("Copy", "c", "copy:"), ("Paste", "v", "paste:"), ("Select All", "a", "selectAll:")] {
            item(edit, name, NSSelectorFromString(method), key: key, responder: true)
        }
        let win = group("Window")
        item(win, "Open Command Center", #selector(showWindow), key: "1")
        item(win, "Back", #selector(back), key: "[")
        item(win, "Forward", #selector(forward), key: "]")
        item(win, "Reload", #selector(reload), key: "r")
        win.addItem(.separator())
        item(win, "Minimize", #selector(NSWindow.performMiniaturize(_:)), key: "m", responder: true)
        item(win, "Close", #selector(NSWindow.performClose(_:)), key: "w", responder: true)
        NSApp.mainMenu = main
        NSApp.windowsMenu = win

        bar = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let symbol = NSImage(named: "StatusTemplate") ?? NSImage(systemSymbolName: "atom", accessibilityDescription: appName)
        symbol?.isTemplate = true
        bar.button?.image = symbol
        bar.button?.setAccessibilityLabel(appName)
        menu.autoenablesItems = false
        connection = item(menu, "Checking library…")
        counts = item(menu, "Library totals unavailable")
        libraryCounts = item(menu, "")
        menu.addItem(.separator())
        item(menu, "Open Command Center", #selector(showWindow))
        webItem = item(menu, "Open in Browser", #selector(openBrowser))
        syncItem = item(menu, "Sync Now", #selector(syncNow))
        storageItem = item(menu, "Storage Manager", #selector(showStorage))
        menu.addItem(.separator())
        loginItem = item(menu, "Start at Login", #selector(toggleLogin))
        item(menu, "Settings…", #selector(showSettings))
        menu.addItem(.separator())
        item(menu, "Quit Command Center", #selector(quit))
        menu.delegate = self
        bar.menu = menu
    }

    func menuWillOpen(_ menu: NSMenu) {
        service.refreshCounts()
        updateMenu()
    }

    private func updateMenu() {
        webItem.isEnabled = service.isReady
        storageItem.isEnabled = service.isReady
        let otherLibrary = web?.url?.query != nil
        webItem.title = otherLibrary ? "Open Main Library in Browser" : "Open in Browser"
        syncItem.isEnabled = service.isReady && !syncing && !otherLibrary
        syncItem.title = otherLibrary ? "Sync in Selected Library" : (syncing ? "Syncing…" : "Sync Now")
        updateLogin()
    }

    @objc private func back() { if web?.canGoBack == true { web?.goBack() } }
    @objc private func forward() { if web?.canGoForward == true { web?.goForward() } }
    @objc private func reload() { if let web { web.reload() } else { retryLaunch() } }
    @objc private func quit() { NSApp.terminate(nil) }

    @objc func openBrowser() {
        guard service.isReady else { return }
        savePlace { [weak self] in
            if let self, self.service.isReady { NSWorkspace.shared.open(self.service.baseURL) }
        }
    }

    @objc func showStorage() {
        guard service.isReady else { return }
        showWindow()
        pendingStorage = !pageReady
        guard pageReady else { return }
        web?.evaluateJavaScript("location.hash = '#storage'")
    }

    // Use the site's exact local sync workflow so feedback, the workspace
    // guard, concurrency limits and the separate ChatGPT review all apply.
    @objc func syncNow() {
        guard service.isReady, !syncing, web?.url?.query == nil else { return }
        showWindow()
        syncing = true
        updateMenu()
        let script = """
        for (let n = 0; n < 100; n++) {
          if (location.search) return false;
          if (document.querySelector('#sync-now[aria-busy="true"]')) return true;
          if (typeof syncNow === 'function' && document.querySelector('#sync-now:enabled')) {
            await syncNow();
            return true;
          }
          await new Promise(resolve => setTimeout(resolve, 80));
        }
        return false;
        """
        runSyncWhenReady(script, attempts: 60)
    }

    private func runSyncWhenReady(_ script: String, attempts: Int) {
        guard syncing, service.isReady else { return }
        if !pageReady && attempts > 0 {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { [weak self] in
                self?.runSyncWhenReady(script, attempts: attempts - 1)
            }
            return
        }
        guard let web, pageReady, web.url?.query == nil else {
            syncing = false
            updateMenu()
            showProblem("Open the intended library and use Sync now in its window.")
            return
        }
        web.callAsyncJavaScript(script, arguments: [:], in: nil, in: .page) { [weak self, weak web] result in
            guard let self, self.web === web else { return }
            self.syncing = false
            self.service.refreshCounts()
            self.updateMenu()
            if (try? result.get() as? Bool) != true {
                self.showProblem("Check the sync status in the library window before trying again.")
            }
        }
    }

    private func showProblem(_ message: String) {
        let alert = NSAlert()
        alert.messageText = appName
        alert.informativeText = message
        alert.runModal()
    }

    @objc func showSettings() {
        if settings == nil {
            let panel = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 446, height: 256),
                                 styleMask: [.titled, .closable], backing: .buffered, defer: false)
            panel.title = "Command Center Settings"
            panel.isReleasedWhenClosed = false
            panel.isRestorable = false
            let login = NSButton(checkboxWithTitle: "Start at Login", target: self, action: #selector(toggleLogin))
            let detail = NSTextField(wrappingLabelWithString: "")
            detail.preferredMaxLayoutWidth = 380
            detail.textColor = .secondaryLabelColor
            let approval = NSButton(title: "Open Login Items…", target: self, action: #selector(openLoginItems))
            let title = NSTextField(labelWithString: "Local website")
            title.font = .boldSystemFont(ofSize: 13)
            let address = NSTextField(labelWithString: service.baseURL.absoluteString)
            address.isSelectable = true
            address.font = .monospacedSystemFont(ofSize: 13, weight: .regular)
            let copy = NSButton(title: "Copy Address", target: self, action: #selector(copyAddress))
            let stack = NSStackView(views: [login, detail, approval, title, NSStackView(views: [address, copy])])
            stack.orientation = .vertical
            stack.alignment = .leading
            stack.spacing = 10
            stack.translatesAutoresizingMaskIntoConstraints = false
            let content = panel.contentView!
            content.addSubview(stack)
            NSLayoutConstraint.activate([
                stack.topAnchor.constraint(equalTo: content.topAnchor, constant: 26),
                stack.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 28),
                detail.widthAnchor.constraint(equalToConstant: 380)
            ])
            settings = panel
            loginCheck = login
            loginHelp = detail
            loginApproval = approval
            panel.center()
        }
        updateLogin()
        settings?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        if finishedLaunching { updateLogin(); service.refreshCounts() }
    }

    private func updateLogin() {
        let status = SMAppService.mainApp.status
        let needsApproval = status == .requiresApproval
        let state: NSControl.StateValue = status == .enabled ? .on : (needsApproval ? .mixed : .off)
        loginItem.state = state
        loginCheck?.allowsMixedState = needsApproval
        loginCheck?.state = state
        loginApproval?.isHidden = !needsApproval
        loginHelp?.stringValue = needsApproval
            ? "Allow Command Center in System Settings to finish enabling startup, or turn this option off."
            : "Start quietly in the menu bar when you sign in. This leaves your ChatGPT schedule unchanged."
    }

    @objc private func toggleLogin() {
        let registration = SMAppService.mainApp
        do {
            switch registration.status {
            case .enabled, .requiresApproval: try registration.unregister()
            default: try registration.register()
            }
        } catch {
            showProblem("macOS couldn’t change Start at Login. \(error.localizedDescription)")
        }
        updateLogin()
        if registration.status == .requiresApproval { showSettings() }
    }

    @objc private func openLoginItems() { SMAppService.openSystemSettingsLoginItems() }
    @objc private func copyAddress() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(service.baseURL.absoluteString, forType: .string)
    }
}

@main
enum CommandCenter {
    @MainActor
    static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.regular)
        #if NATIVE_SMOKE
        NativeSmoke.run(delegate)
        #endif
        withExtendedLifetime(delegate) { app.run() }
    }
}
