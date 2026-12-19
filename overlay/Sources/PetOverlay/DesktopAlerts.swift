import PetCore
import UserNotifications

final class DesktopAlerts: NSObject, UNUserNotificationCenterDelegate {
    private let center = UNUserNotificationCenter.current()
    private let sender: SocketSender
    private var latest: [String: String] = [:]
    private var accepted: [String: String] = [:]

    init(sender: SocketSender) {
        self.sender = sender
        super.init()
        center.delegate = self
    }

    private var nextCheck: TimeInterval = 0

    func reportAvailability(at now: TimeInterval) {
        guard now >= nextCheck else { return }
        nextCheck = now + 5
        center.getNotificationSettings { [weak self] settings in
            guard settings.authorizationStatus == .authorized, settings.alertSetting == .enabled else { return }
            DispatchQueue.main.async { self?.sender.send(["kind": "desktop_ready"]) }
        }
    }

    func receive(_ alert: DesktopAlert) {
        if alert.remove {
            guard latest[alert.session] == alert.id || latest[alert.session] == nil else { return }
            latest[alert.session] = nil
            accepted[alert.session] = nil
            clear(alert.session)
            reply(alert.id, "removed")
            return
        }
        if latest[alert.session] == alert.id {
            if accepted[alert.session] == alert.id { reply(alert.id, "accepted") }
            return
        }
        latest[alert.session] = alert.id
        Task { @MainActor in
            do {
                guard try await center.requestAuthorization(options: [.alert, .sound]) else {
                    reply(alert.id, "denied")
                    return
                }
                guard latest[alert.session] == alert.id else { return }
                let content = UNMutableNotificationContent()
                content.title = alert.title
                content.body = alert.body
                content.userInfo = ["id": alert.id]
                if alert.sound != "silent" {
                    content.sound = UNNotificationSound(named: .init(alert.sound + ".aiff"))
                }
                try await center.add(UNNotificationRequest(identifier: alert.session, content: content, trigger: nil))
                guard latest[alert.session] == alert.id else {
                    if latest[alert.session] == nil { clear(alert.session) }
                    return
                }
                accepted[alert.session] = alert.id
                reply(alert.id, "accepted")
            } catch {
                NSLog("Desktop notification failed: %@", error.localizedDescription)
                if latest[alert.session] == alert.id { latest[alert.session] = nil }
                reply(alert.id, "failed")
            }
        }
    }

    private func clear(_ session: String) {
        center.removePendingNotificationRequests(withIdentifiers: [session])
        center.removeDeliveredNotifications(withIdentifiers: [session])
    }

    private func reply(_ id: String, _ status: String) {
        sender.send(["kind": "desktop", "id": id, "status": status])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .list, .sound])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        if response.actionIdentifier == UNNotificationDefaultActionIdentifier,
           let id = response.notification.request.content.userInfo["id"] as? String {
            DispatchQueue.main.async { self.reply(id, "activated") }
        }
        completionHandler()
    }
}
