// The settings and status page in the app's own window, instead of a browser tab.
//
// It's the same page the downloader serves at http://localhost:8090 (which still works in any
// browser), shown in a WKWebView. While the window is open the app shows in the Dock and has a
// menu bar with Edit (so copy and paste work in the fields); when it closes, the app goes back to
// living in the menu bar only. Links to other sites open in the default browser.

import AppKit
import CoreLocation
import WebKit

@MainActor
final class SettingsWindow: NSObject, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate,
                            WKScriptMessageHandler, CLLocationManagerDelegate {
    static let shared = SettingsWindow()

    private var window: NSWindow?
    private var web: WKWebView?
    private var port = 8090
    private var path = "/"
    private var locator: CLLocationManager?

    func show(port: Int, path: String = "/") {
        if let window, let web {
            bringForward(window)
            guard port != self.port || path != "/" else { return }
            // Don't lose settings that were changed but not saved.
            web.evaluateJavaScript("typeof dirty !== 'undefined' && dirty") { result, _ in
                if (result as? Bool) == true {
                    let a = NSAlert()
                    a.messageText = "Leave the settings without saving?"
                    a.informativeText = "You've changed some settings without saving them."
                    a.addButton(withTitle: "Stay Here")
                    a.addButton(withTitle: "Leave Without Saving")
                    guard a.runModal() == .alertSecondButtonReturn else { return }
                }
                self.port = port
                self.path = path
                web.load(URLRequest(url: self.pageURL))
            }
            return
        }
        self.port = port
        self.path = path
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()          // nothing to keep: the page holds no data
        // "Use this computer's location": WKWebView's own geolocation doesn't work in a Mac app, so
        // the page asks the app (window.webkit.messageHandlers.locate) and the app asks Core Location.
        config.userContentController.add(WeakHandler(self), name: "locate")
        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.setValue(false, forKey: "drawsBackground")      // no white flash before the dark page draws

        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 860, height: 760),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable],
                              backing: .buffered, defer: false)
        window.title = "Astro Session Downloader"
        window.contentMinSize = NSSize(width: 560, height: 480)
        window.backgroundColor = NSColor(red: 0x0f / 255, green: 0x12 / 255, blue: 0x16 / 255, alpha: 1)
        window.contentView = web
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.setFrameAutosaveName("SettingsWindow")    // remembers its size and place
        if !window.setFrameUsingName("SettingsWindow") { window.center() }

        self.window = window
        self.web = web
        web.load(URLRequest(url: pageURL))
        bringForward(window)
    }

    private var pageURL: URL { URL(string: "http://localhost:\(port)\(path)")! }

    private func bringForward(_ window: NSWindow) {
        NSApp.setActivationPolicy(.regular)
        NSApp.mainMenu = Self.mainMenu()
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
    }

    // MARK: closing

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        // Ask the page whether there are unsaved changes.
        guard let web else { return true }
        web.evaluateJavaScript("typeof dirty !== 'undefined' && dirty") { result, _ in
            guard (result as? Bool) == true else { sender.close(); self.closed(); return }
            let a = NSAlert()
            a.messageText = "Save your changes?"
            a.informativeText = "You've changed some settings without saving them."
            a.addButton(withTitle: "Save")
            a.addButton(withTitle: "Cancel")
            a.addButton(withTitle: "Don't Save")
            a.beginSheetModal(for: sender) { answer in
                switch answer {
                case .alertFirstButtonReturn:
                    web.evaluateJavaScript("document.getElementById('settings').requestSubmit()")
                case .alertThirdButtonReturn:
                    web.evaluateJavaScript("dirty = false") { _, _ in sender.close(); self.closed() }
                default:
                    break
                }
            }
        }
        return false
    }

    private func closed() {
        window = nil
        web = nil
        NSApp.setActivationPolicy(.accessory)               // back to the menu bar only
    }

    // MARK: the page

    /// Links to other sites (the website, ntfy, Discord) open in the default browser.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        if let url = action.request.url, url.host != "localhost", url.host != "127.0.0.1",
           url.scheme == "http" || url.scheme == "https" {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    /// target="_blank" links.
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    /// The downloader isn't answering (stopped, or still starting): say so instead of a blank window.
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        webView.loadHTMLString("""
            <body style="background:#0f1216;color:#e6e9ee;font:15px -apple-system;padding:40px">
            <h3>The downloader isn't answering yet.</h3>
            <p style="color:#a9b2bf">If you've just started it, give it a few seconds. Otherwise turn on
            Daily Downloads in the menu bar menu, or choose More → Restart Downloader.</p>
            <p><a href="\(pageURL.absoluteString)" style="color:#6fcf87">Try again</a></p></body>
            """, baseURL: nil)
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor () -> Void) {
        let a = NSAlert()
        a.messageText = message
        if let window { a.beginSheetModal(for: window) { _ in completionHandler() } } else { a.runModal(); completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor (Bool) -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Cancel")
        if let window {
            a.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
        } else {
            completionHandler(a.runModal() == .alertFirstButtonReturn)
        }
    }

    // MARK: location

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "locate" else { return }
        let m = locator ?? CLLocationManager()
        locator = m
        m.delegate = self
        m.desiredAccuracy = kCLLocationAccuracyKilometer
        switch m.authorizationStatus {
        case .notDetermined: m.requestWhenInUseAuthorization()     // asks; the answer comes below
        case .denied, .restricted: located(nil, "Location is off for this app: System Settings → Privacy & Security → Location Services. Or type it in.")
        default: m.requestLocation()
        }
    }

    nonisolated func locationManagerDidChangeAuthorization(_ m: CLLocationManager) {
        Task { @MainActor in
            switch m.authorizationStatus {
            case .notDetermined: break
            case .denied, .restricted: self.located(nil, "Location wasn't allowed. Type it in (a map app shows it).")
            default: m.requestLocation()
            }
        }
    }

    nonisolated func locationManager(_ m: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        let c = locations.last?.coordinate
        Task { @MainActor in self.located(c, "Not available. Type it in (a map app shows it).") }
    }

    nonisolated func locationManager(_ m: CLLocationManager, didFailWithError error: Error) {
        NSLog("location: %@ (authorization %d)", "\(error)", m.authorizationStatus.rawValue)
        Task { @MainActor in self.located(nil, "Not available. Type it in (a map app shows it); two decimals is plenty.") }
    }

    private func located(_ c: CLLocationCoordinate2D?, _ failure: String) {
        guard let web else { return }
        if let c {
            web.evaluateJavaScript("asdLocated(\(c.latitude), \(c.longitude))")
        } else {
            let text = (try? String(data: JSONEncoder().encode(failure), encoding: .utf8)) ?? "\"\""
            web.evaluateJavaScript("asdLocateFailed(\(text))")
        }
    }

    // MARK: menus while the window is open

    private static func mainMenu() -> NSMenu {
        let main = NSMenu()

        let app = NSMenu()
        app.addItem(withTitle: "About Astro Session Downloader", action: #selector(SettingsWindow.about), keyEquivalent: "").target = shared
        app.addItem(.separator())
        app.addItem(withTitle: "Hide", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(.separator())
        app.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "q")
        main.addItem(submenu(app, "Astro Session Downloader"))

        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        main.addItem(submenu(edit, "Edit"))

        let view = NSMenu(title: "View")
        view.addItem(withTitle: "Reload", action: #selector(SettingsWindow.reload), keyEquivalent: "r").target = shared
        main.addItem(submenu(view, "View"))

        let win = NSMenu(title: "Window")
        win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        main.addItem(submenu(win, "Window"))
        return main
    }

    private static func submenu(_ menu: NSMenu, _ title: String) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        item.submenu = menu
        return item
    }

    @objc func about() { Model.shared.about() }
    @objc func reload() { web?.reload() }
}

/// WKUserContentController keeps its handlers alive; this stops it keeping the window object alive too.
private final class WeakHandler: NSObject, WKScriptMessageHandler {
    weak var target: (any WKScriptMessageHandler)?
    init(_ target: any WKScriptMessageHandler) { self.target = target }
    func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
        target?.userContentController(c, didReceive: m)
    }
}
