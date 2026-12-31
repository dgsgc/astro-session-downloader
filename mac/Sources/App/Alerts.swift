// The alert after a download, shown by the app so it carries the app's name and icon, and opens the
// results when clicked.
//
// The downloader holds each alert out in /api/state for a few seconds (asd/alerts.py). The app takes
// it only when macOS lets it show notifications; otherwise the downloader shows the plain one.

import AppKit
import UserNotifications

@MainActor
final class Alerts: NSObject, UNUserNotificationCenterDelegate {
    static let shared = Alerts()
    private var center: UNUserNotificationCenter { .current() }
    private var asked = false
    private var seen: Int?

    func start() { center.delegate = self }

    /// macOS asks the person once and remembers the answer.
    func askOnce() {
        guard !asked else { return }
        asked = true
        Task {
            guard await center.notificationSettings().authorizationStatus == .notDetermined else { return }
            _ = try? await center.requestAuthorization(options: [.alert])
        }
    }

    func show(_ a: [String: Any]) async {
        guard let id = a["id"] as? Int, id != seen, let title = a["title"] as? String else { return }
        let settings = await center.notificationSettings()
        guard settings.authorizationStatus == .authorized,
              settings.alertSetting == .enabled || settings.notificationCenterSetting == .enabled,
              let req = Model.shared.request("/api/take-alert", ["id": id]) else { return }
        seen = id
        guard let (data, _) = try? await URLSession.shared.data(for: req),
              (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["ok"] as? Bool == true else { return }
        let c = UNMutableNotificationContent()
        c.title = title
        c.body = a["body"] as? String ?? ""
        c.userInfo = ["path": a["path"] as? String ?? "/"]
        try? await center.add(UNNotificationRequest(identifier: UUID().uuidString, content: c, trigger: nil))
    }

    // Show it even while the app's own window is in front.
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            willPresent notification: UNNotification) async -> UNNotificationPresentationOptions {
        [.banner, .list]
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            didReceive response: UNNotificationResponse) async {
        let path = response.notification.request.content.userInfo["path"] as? String ?? "/"
        guard response.actionIdentifier == UNNotificationDefaultActionIdentifier, path.hasPrefix("/") else { return }
        await MainActor.run { Model.shared.openPage(path) }
    }
}
