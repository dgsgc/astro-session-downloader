// The downloader's background service: a plain LaunchAgent in ~/Library/LaunchAgents that runs
// this app's asd-launcher. It starts at login, restarts if it stops (KeepAlive) and runs whether
// or not the menu is open.
//
// The label is the same one tools/install_service_mac.sh uses, so installing the app replaces a
// from-source install instead of running two (which would both want port 8090).
//
// Why not SMAppService.agent: macOS ties an app-registered agent to the signature of the build
// that registered it, so an updated app (new signature) is refused until the record is reset by
// hand. A plain LaunchAgent has no such tie, and the app rewrites it when moved or updated.

import Foundation

enum Agent {
    static let label = "io.github.dgsgc.astro-session-downloader"
    static var plist: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/\(label).plist")
    }
    static var domain: String { "gui/\(getuid())" }
    static var launcher: String { Bundle.main.bundleURL.appendingPathComponent("Contents/MacOS/asd-launcher").path }
    static var build: String { Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "0" }

    /// Is the service installed (whether or not it's running right now)?
    static var installed: Bool { FileManager.default.fileExists(atPath: plist.path) }

    static func contents() -> [String: Any] {
        [
            "Label": label,
            "ProgramArguments": [launcher],
            "RunAtLoad": true,
            "KeepAlive": true,
            "ThrottleInterval": 10,
            "ProcessType": "Standard",
            "AssociatedBundleIdentifiers": [Bundle.main.bundleIdentifier ?? "io.github.dgsgc.astro-session-downloader.app"],
            // Lets a later launch of the app see that the service runs an older build.
            "EnvironmentVariables": ["ASD_APP_BUILD": build],
        ]
    }

    /// Write the plist and (re)load it. Safe to call when it's already installed.
    static func install() throws {
        let data = try PropertyListSerialization.data(fromPropertyList: contents(), format: .xml, options: 0)
        try FileManager.default.createDirectory(at: plist.deletingLastPathComponent(), withIntermediateDirectories: true)
        _ = launchctl(["bootout", "\(domain)/\(label)"])
        try data.write(to: plist, options: .atomic)
        // bootout returns while the old service is still stopping, and until it has gone bootstrap
        // fails with 5 (Input/output error). Wait for it, then try a few times more.
        let deadline = Date().addingTimeInterval(30)
        while loaded && Date() < deadline { Thread.sleep(forTimeInterval: 0.25) }
        var (code, out) = (Int32(0), "")
        for attempt in 0..<5 {
            (code, out) = launchctl(["bootstrap", domain, plist.path])
            if code == 0 || code == 37 { return }       // 37: already loaded
            if attempt < 4 { Thread.sleep(forTimeInterval: 1) }
        }
        throw NSError(domain: "Agent", code: Int(code),
                      userInfo: [NSLocalizedDescriptionKey: "launchctl bootstrap failed (\(code)): \(out)"])
    }

    /// Does launchd have the service loaded (running or not)?
    static var loaded: Bool { launchctl(["print", "\(domain)/\(label)"]).0 == 0 }

    static func remove() {
        _ = launchctl(["bootout", "\(domain)/\(label)"])
        try? FileManager.default.removeItem(at: plist)
    }

    static func restart() {
        _ = launchctl(["kickstart", "-k", "\(domain)/\(label)"])
    }

    /// Installed, but for another copy or build of the app (moved, updated, or a from-source install)?
    static var outOfDate: Bool {
        guard let d = NSDictionary(contentsOf: plist) as? [String: Any] else { return false }
        let args = d["ProgramArguments"] as? [String] ?? []
        let env = d["EnvironmentVariables"] as? [String: String] ?? [:]
        return args.first != launcher || env["ASD_APP_BUILD"] != build
    }

    @discardableResult
    static func launchctl(_ args: [String]) -> (Int32, String) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        p.arguments = args
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        do { try p.run() } catch { return (-1, "\(error)") }
        let out = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        p.waitUntilExit()
        return (p.terminationStatus, out.trimmingCharacters(in: .whitespacesAndNewlines))
    }
}
