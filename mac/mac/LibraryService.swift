import Foundation

// Only the launcher reads the pinned location. A missing disk must never result in
// an empty library being created at the mount point.
private struct LibraryLocation {
    let root: String
    let workspace: String

    enum CheckError: Error { case offline, invalid, python }

    struct Verified {
        let identity: [UInt64]
        let python: String
    }

    // This bootstrap is part of the installed app. Run it with an isolated
    // Python search path *before* importing code from a removable volume.
    // Match scan_library.workspace_code; never derive a new pin on startup.
    private static let bootstrap = #"""
    import hashlib, os, pathlib, runpy, sqlite3, sys
    if sys.version_info < (3, 9):
        sys.exit(1)
    sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE t USING fts5(x)")
    root = pathlib.Path(sys.argv[1])
    script = root / "command_center.py"
    db = root / "data" / "workspace.sqlite3"
    digest = hashlib.blake2s(digest_size=8)
    try:
        if not script.is_file() or script.is_symlink() or not db.is_file():
            sys.exit(78)
        for item in (root, db):
            if item.resolve(strict=True) != item:
                sys.exit(78)
            info = item.stat()
            digest.update(os.fsencode(item) + b"\0")
            digest.update(f"{info.st_dev}:{info.st_ino}\0".encode("ascii"))
        if digest.hexdigest() != sys.argv[2]:
            sys.exit(78)
    except (OSError, RuntimeError):
        sys.exit(78)
    if len(sys.argv) > 3:
        sys.argv = [str(script), *sys.argv[3:]]
        sys.path.insert(0, str(root))
        runpy.run_path(str(script), run_name="__main__")
    """#

    func process(python: String, arguments: [String] = []) -> Process {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: python)
        process.currentDirectoryURL = URL(fileURLWithPath: "/")
        process.arguments = ["-I", "-S", "-B", "-c", Self.bootstrap, root, workspace] + arguments
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        return process
    }

    func verify(reusing previous: Verified?) throws -> Verified {
        guard root.hasPrefix("/"), root != "/", workspace.utf8.count == 16,
              workspace.allSatisfy({ "0123456789abcdef".contains($0) }) else { throw CheckError.invalid }
        let files = FileManager.default
        guard files.fileExists(atPath: root) else { throw CheckError.offline }
        var identity: [UInt64] = []
        for (suffix, type) in [("", FileAttributeType.typeDirectory), ("/data", .typeDirectory),
                               ("/data/workspace.sqlite3", .typeRegular), ("/command_center.py", .typeRegular)] {
            let attrs = try files.attributesOfItem(atPath: root + suffix)
            guard attrs[.type] as? FileAttributeType == type,
                  let device = attrs[.systemNumber] as? NSNumber,
                  let inode = attrs[.systemFileNumber] as? NSNumber else { throw CheckError.invalid }
            identity += [device.uint64Value, inode.uint64Value]
        }
        if let previous, previous.identity == identity { return previous }
        for python in ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
        where files.isExecutableFile(atPath: python) {
            let check = process(python: python)
            do { try check.run() } catch { continue }
            check.waitUntilExit()
            if check.terminationStatus == 78 { throw CheckError.invalid }
            if check.terminationStatus == 0 { return Verified(identity: identity, python: python) }
        }
        throw CheckError.python
    }
}

private final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

@MainActor
final class LibraryService {
    enum State: Equatable { case waiting, starting, ready, failed(String) }
    private struct Status: Decodable, Equatable {
        let workspace: String
        let conversations, projects, images: Int
    }

    let baseURL = URL(string: "http://127.0.0.1:8765/")!
    var onState: ((State) -> Void)?
    var onCounts: ((Int, Int, Int) -> Void)?
    private(set) var state: State?
    var isReady: Bool { state == .ready }

    private let location: LibraryLocation
    private let session: URLSession
    private var verified: LibraryLocation.Verified?
    private var status: Status?
    private var child: Process?
    private var launchingSince: Date?
    private var failedLaunch = false
    private var running = false
    private var work: Task<Void, Never>?
    private var timer: Timer?

    init(root: String? = Bundle.main.object(forInfoDictionaryKey: "LibraryRoot") as? String,
         workspace: String? = Bundle.main.object(forInfoDictionaryKey: "LibraryWorkspace") as? String) {
        location = LibraryLocation(root: root ?? "", workspace: workspace ?? "")
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.urlCredentialStorage = nil
        config.httpCookieStorage = nil
        config.connectionProxyDictionary = [:]
        config.timeoutIntervalForRequest = 4
        config.timeoutIntervalForResource = 6
        session = URLSession(configuration: config, delegate: NoRedirects(), delegateQueue: nil)
    }

    func start() {
        guard !running else { return }
        running = true
        publish(.starting)
        retry()
    }

    func retry() {
        failedLaunch = false
        refreshCounts()
    }

    func refreshCounts() {
        guard running, work == nil else { return }
        timer?.invalidate()
        work = Task { [weak self] in
            guard let self else { return }
            await self.check()
            guard !Task.isCancelled, self.running else { return }
            self.work = nil
            let interval: TimeInterval = self.isReady ? 10 : (self.state == .starting ? 0.25 : 4)
            self.timer = Timer.scheduledTimer(withTimeInterval: interval, repeats: false) { [weak self] _ in
                Task { @MainActor in self?.refreshCounts() }
            }
        }
    }

    func stop() {
        running = false
        work?.cancel()
        work = nil
        timer?.invalidate()
        timer = nil
        releaseChild()
        verified = nil
        status = nil
        state = nil
    }

    private func releaseChild() {
        // An already-running verified server belongs to its original launcher.
        if let child, child.isRunning { child.terminate() }
        child = nil
        launchingSince = nil
    }

    private func publish(_ value: State) {
        if value != .ready { status = nil }
        guard state != value else { return }
        state = value
        onState?(value)
    }

    private func check() async {
        let previous = verified
        let result = await Task.detached(priority: .utility) { [location] in
            Result { try location.verify(reusing: previous) }
        }.value
        guard !Task.isCancelled else { return }
        switch result {
        case .failure(let error):
            releaseChild()
            verified = nil
            failedLaunch = false
            switch error {
            case LibraryLocation.CheckError.offline: publish(.waiting)
            case LibraryLocation.CheckError.python:
                publish(.failed("Install Python 3.9 or later with SQLite FTS5, then retry."))
            default:
                publish(.failed("Couldn’t verify the saved library. Check that the original drive and library are available."))
            }
            return
        case .success(let current):
            verified = current
        }

        if let child, !child.isRunning {
            let startupFailure = launchingSince != nil
            releaseChild()
            if startupFailure {
                failedLaunch = true
                publish(.failed("Command Center couldn’t start. Check the library and local port 8765, then retry."))
            }
        }
        let endpoint = baseURL.appendingPathComponent("api/mac/status")
        do {
            let (bytes, response) = try await session.bytes(from: endpoint)
            try Task.checkCancellation()
            guard let http = response as? HTTPURLResponse, http.statusCode == 200, http.url == endpoint,
                  response.mimeType == "application/json", response.expectedContentLength <= 4096 else {
                throw URLError(.badServerResponse)
            }
            var data = Data()
            for try await byte in bytes {
                guard data.count < 4096 else { throw URLError(.badServerResponse) }
                data.append(byte)
            }
            let value = try JSONDecoder().decode(Status.self, from: data)
            guard value.workspace == location.workspace else { throw URLError(.badServerResponse) }
            guard !Task.isCancelled else { return }
            launchingSince = nil
            failedLaunch = false
            publish(.ready)
            if value != status {
                status = value
                onCounts?(value.conversations, value.projects, value.images)
            }
        } catch let error as URLError where error.code == .cannotConnectToHost {
            guard !Task.isCancelled, !failedLaunch else { return }
            launchIfNeeded()
        } catch {
            guard !Task.isCancelled else { return }
            publish(.failed("Couldn’t confirm the library on local port 8765. Close any other app using this port, then retry."))
        }
    }

    private func launchIfNeeded() {
        guard let verified else { return }
        if let child, child.isRunning {
            if let since = launchingSince, Date().timeIntervalSince(since) < 60 { return }
            releaseChild()
            failedLaunch = true
            publish(.failed("The local server stopped responding. Retry to start it again."))
            return
        }
        publish(.starting)
        let process = location.process(python: verified.python, arguments: [
            "--port", "8765", "--workspace", location.workspace, "--parent-pid", String(getpid())
        ])
        do {
            try process.run()
            child = process
            launchingSince = Date()
        } catch {
            failedLaunch = true
            publish(.failed("Couldn’t open Python. Check your installation, then retry."))
        }
    }
}
