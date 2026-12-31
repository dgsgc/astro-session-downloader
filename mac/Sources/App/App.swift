// Astro Session Downloader for Mac: a menu-bar app that installs and controls the downloader.
//
// The downloader itself runs as a LaunchAgent (Agent.swift → asd-launcher → the bundled Python
// running `python -m asd serve`), so it starts at login, restarts if it stops and keeps its daily
// schedule when this menu is quit. This app only shows its status and opens things: settings
// are made on the downloader's own page, http://localhost:8090, shown in the app's own window.

import AppKit
import ServiceManagement
import SwiftUI

@main
struct DownloaderApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var model = Model.shared

    var body: some Scene {
        MenuBarExtra {
            MenuContent().environmentObject(model)
        } label: {
            Image(systemName: model.downloading ? "tray.and.arrow.down.fill" : "tray.and.arrow.down")
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationWillFinishLaunching(_ note: Notification) {
        // Before launching ends, or a click on an alert that opened the app would be missed.
        if !CommandLine.arguments.contains("--uninstall") { Alerts.shared.start() }
    }

    func applicationDidFinishLaunching(_ note: Notification) {
        // "Astro Session Downloader.app/Contents/MacOS/Astro Session Downloader" --uninstall: stop the
        // downloader and remove its background item (and the menu's login item). Settings stay.
        if CommandLine.arguments.contains("--uninstall") {
            Agent.remove()
            try? SMAppService.mainApp.unregister()
            print("Stopped the downloader and removed its background item. Settings and logs are still in \(Paths.data.path)")
            exit(0)
        }
        Model.shared.firstLaunch()
    }

    /// Opening the app again (from Applications or Spotlight) while it's running: show the settings.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        Task { @MainActor in Model.shared.openPage() }
        return false
    }
}

// MARK: - What the menu shows

struct MenuContent: View {
    @EnvironmentObject var model: Model

    var body: some View {
        Text(model.statusLine)
        if let next = model.nextLine { Text(next) }
        if let u = model.update {
            Button("Version \(u.version) Is Out…") { NSWorkspace.shared.open(u.url) }
        }
        Divider()
        Button(model.setUp ? "Open Settings and Status…" : "Set Up…") { model.openPage() }
            .keyboardShortcut("o")
            .disabled(!model.running)
        Button(model.downloading ? "Downloading…" : "Download Now") { model.downloadNow() }
            .disabled(!model.answering || !model.setUp || model.downloading)
        Button("Open Download Folder") { model.openDownloadFolder() }
            .disabled(model.downloadRoot == nil)
        Divider()
        Menu("More") {
            Button("Latest Results…") { model.openPage("/frames?run=") }.disabled(!model.running || !model.setUp)
            Button("Frame Quality…") { model.openPage("/frames") }.disabled(!model.running || !model.setUp)
            Button("Show Log") { model.showLog() }
            Button("Open Settings Folder") { NSWorkspace.shared.open(Paths.data) }
            Button("Website and Help") { NSWorkspace.shared.open(Paths.website) }
            Button("Restart Downloader") { Agent.restart() }.disabled(!model.running)
        }
        Toggle("Daily Downloads", isOn: Binding(get: { model.running }, set: { model.setRunning($0) }))
        Toggle("Show This Menu at Login", isOn: Binding(get: { model.menuAtLogin }, set: { model.setMenuAtLogin($0) }))
        Divider()
        Button("About Astro Session Downloader") { model.about() }
        Button("Quit Menu (Downloads Carry On)") { NSApp.terminate(nil) }
            .keyboardShortcut("q")
    }
}

// MARK: - Files

enum Paths {
    static let data: URL = {
        let u = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Astro Session Downloader", isDirectory: true)
        try? FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)
        return u
    }()
    static var config: URL { data.appendingPathComponent("config.toml") }
    static var log: URL { data.appendingPathComponent("asd.log") }
    static var console: URL { data.appendingPathComponent("console.log") }
    static var token: URL { data.appendingPathComponent(".page-token") }
    static let website = URL(string: "https://astroimagingtools.com/astro-session-downloader/")!
}

// MARK: - The model

@MainActor
final class Model: ObservableObject {
    static let shared = Model()

    @Published var running = false              // the background service is installed
    @Published var menuAtLogin = false
    @Published var answering = false            // its page answers
    @Published var setUp = false                // saved settings with no problems
    @Published var downloading = false
    @Published var progress = ""
    @Published var lastTitle: String?
    @Published var lastWhen: Date?
    @Published var downloadRoot: String?
    @Published var schedule: String?
    @Published var update: (version: String, url: URL)?

    private var timer: Timer?

    var appVersion: String { Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "?" }

    var statusLine: String {
        if !running { return "Daily downloads are off" }
        if !answering { return "Starting…" }
        if !setUp { return "Not set up yet: choose Set Up…" }
        if downloading { return progress.isEmpty ? "Downloading…" : progress }
        guard let t = lastTitle else { return "No downloads yet" }
        guard let w = lastWhen else { return t }
        let f = RelativeDateTimeFormatter()
        f.unitsStyle = .full
        return "\(t), \(f.localizedString(for: w, relativeTo: Date()))"
    }

    var nextLine: String? { running && setUp && answering ? schedule : nil }

    /// The page's port: [web] port in config.toml, else 8090.
    var webPort: Int {
        guard let text = try? String(contentsOf: Paths.config, encoding: .utf8) else { return 8090 }
        var inWeb = false
        for raw in text.split(separator: "\n") {
            let line = raw.trimmingCharacters(in: .whitespaces)
            if line.hasPrefix("[") { inWeb = line == "[web]"; continue }
            if inWeb, line.hasPrefix("port"), let eq = line.firstIndex(of: "=") {
                let v = line[line.index(after: eq)...].split(separator: "#").first?.trimmingCharacters(in: .whitespaces)
                if let v, let n = Int(v) { return n }
            }
        }
        return 8090
    }

    func firstLaunch() {
        if Bundle.main.bundleURL.path.hasPrefix("/Volumes/") || Bundle.main.bundleURL.path.contains("/AppTranslocation/") {
            alert("Move the app to Applications first",
                  "Drag Astro Session Downloader into your Applications folder and open it from there. "
                  + "The downloader runs from where the app is, so it must stay in one place.")
        }
        refresh()
        if Agent.installed && Agent.outOfDate {
            // Moved, updated, or replacing a from-source install: point the service at this copy.
            setRunning(true)
        } else if !Agent.installed && !UserDefaults.standard.bool(forKey: "DownloaderOff") {
            setRunning(true)
            if !FileManager.default.fileExists(atPath: Paths.config.path) {
                // First run: open the settings page as soon as it answers.
                Task { @MainActor in
                    for _ in 0..<30 {
                        try? await Task.sleep(nanoseconds: 1_000_000_000)
                        await poll()
                        if answering { openPage(); return }
                    }
                    alert("The settings page didn't open",
                          "The downloader didn't start. Choose More → Show Log for details.")
                }
            }
        }
        timer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { _ in
            Task { @MainActor in self.refresh(); await self.poll() }
        }
        Task { await poll() }
    }

    func refresh() {
        running = Agent.installed
        menuAtLogin = SMAppService.mainApp.status == .enabled
    }

    func poll() async {
        guard running else { answering = false; return }
        var req = URLRequest(url: URL(string: "http://127.0.0.1:\(webPort)/api/state")!)
        req.timeoutInterval = 3
        do {
            let (data, resp) = try await URLSession.shared.data(for: req)
            answering = (resp as? HTTPURLResponse)?.statusCode == 200
            guard let j = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
            let problems = j["problems"] as? [Any] ?? []
            let cfgError = j["config_error"] as? String ?? ""
            setUp = FileManager.default.fileExists(atPath: Paths.config.path) && problems.isEmpty && cfgError.isEmpty
            downloading = j["running"] as? Bool ?? false
            progress = j["progress"] as? String ?? ""
            let cfg = j["config"] as? [String: Any] ?? [:]
            let root = cfg["download_root"] as? String ?? ""
            downloadRoot = root.isEmpty ? nil : (root as NSString).expandingTildeInPath
            if let s = cfg["schedule"] as? [String: Any] {
                let on = s["enabled"] as? Bool ?? true
                schedule = on ? "Every day at \(s["at"] as? String ?? "08:00")" : "No daily download (schedule off)"
            }
            if let u = j["update"] as? [String: Any], let v = u["version"] as? String,
               let s = u["url"] as? String, let url = URL(string: s) {
                update = (v, url)
            } else {
                update = nil
            }
            let wanted = (cfg["notify"] as? [String: Any])?["desktop"] as? Bool ?? true
            if setUp && wanted { Alerts.shared.askOnce() }
            if let a = j["alert"] as? [String: Any] { await Alerts.shared.show(a) }
            // The newest real download (a "Check" run copies nothing, so it isn't news here).
            let history = j["history"] as? [[String: Any]] ?? []
            if let last = history.first(where: { !($0["check"] as? Bool ?? false) }) ?? (j["last"] as? [String: Any]) {
                lastTitle = last["title"] as? String
                if let e = last["finished_epoch"] as? Double, e > 0 { lastWhen = Date(timeIntervalSince1970: e) }
            }
        } catch {
            answering = false
        }
    }

    // MARK: actions

    func setRunning(_ on: Bool) {
        UserDefaults.standard.set(!on, forKey: "DownloaderOff")     // remember a deliberate stop
        if on {
            do {
                try Agent.install()
            } catch {
                alert("Couldn't start the downloader", error.localizedDescription)
            }
        } else {
            Agent.remove()
            answering = false
        }
        refresh()
    }

    func setMenuAtLogin(_ on: Bool) {
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
        } catch {
            alert("Couldn't change that", error.localizedDescription)
        }
        refresh()
    }

    /// The settings and status page, in the app's own window (SettingsWindow.swift).
    func openPage(_ path: String = "/") {
        SettingsWindow.shared.show(port: webPort, path: path)
    }

    func openDownloadFolder() {
        guard let root = downloadRoot else { return }
        let url = URL(fileURLWithPath: root, isDirectory: true)
        if !NSWorkspace.shared.open(url) {
            alert("Couldn't open the download folder", "\(root) isn't there. Is the drive connected?")
        }
    }

    /// A request to the page's own API, with the token the service leaves for this user.
    func request(_ path: String, _ body: [String: Any] = [:]) -> URLRequest? {
        guard let text = try? String(contentsOf: Paths.token, encoding: .utf8) else { return nil }
        let parts = text.split(separator: " ").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
        guard parts.count == 2, let url = URL(string: "http://localhost:\(parts[0])\(path)") else { return nil }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue(parts[1], forHTTPHeaderField: "X-ASD-Token")
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        return req
    }

    func downloadNow() {
        guard let req = request("/api/run") else {
            alert("Couldn't start a download", "Choose More → Restart Downloader and try again.")
            return
        }
        Task {
            do {
                let (data, resp) = try await URLSession.shared.data(for: req)
                if (resp as? HTTPURLResponse)?.statusCode != 200 {
                    let msg = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["error"] as? String
                    alert("Couldn't start a download", msg ?? "The downloader said no.")
                } else {
                    downloading = true
                }
            } catch {
                alert("Couldn't start a download", error.localizedDescription)
            }
        }
    }

    func showLog() {
        let file = FileManager.default.fileExists(atPath: Paths.log.path) ? Paths.log : Paths.console
        let console = URL(fileURLWithPath: "/System/Applications/Utilities/Console.app")
        NSWorkspace.shared.open([file], withApplicationAt: console, configuration: NSWorkspace.OpenConfiguration())
    }

    func about() {
        NSApp.activate(ignoringOtherApps: true)
        NSApp.orderFrontStandardAboutPanel(options: [
            .applicationVersion: appVersion,
            .credits: NSAttributedString(string: "Copies last night's light frames off your ASIAIRs as soon as imaging is over, "
                                         + "or every morning, and checks every copy. It only ever reads from "
                                         + "the ASIAIRs.\n\nSettings and logs: \(Paths.data.path)\n\n"
                                         + Paths.website.absoluteString),
        ])
    }

    // MARK: helpers

    func alert(_ title: String, _ text: String) {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = title
        a.informativeText = text
        a.runModal()
    }
}
