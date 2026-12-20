import PetCore
import UserNotifications

struct AlertOwnership {
    private struct Session: Hashable {
        let harness: String
        let session: String

        init(_ alert: DesktopAlert) {
            harness = alert.harness
            session = alert.session
        }
    }

    private var pending: [Session: String] = [:]
    private var displayed: [Session: String] = [:]

    func isPending(_ alert: DesktopAlert) -> Bool {
        pending[Session(alert)] == alert.id
    }

    func isDisplayed(_ alert: DesktopAlert) -> Bool {
        displayed[Session(alert)] == alert.id
    }

    mutating func begin(_ alert: DesktopAlert) {
        pending[Session(alert)] = alert.id
    }

    mutating func cancel(_ alert: DesktopAlert) {
        if isPending(alert) { pending[Session(alert)] = nil }
    }

    mutating func withdraw(_ alert: DesktopAlert) {
        cancel(alert)
        if isDisplayed(alert) { displayed[Session(alert)] = nil }
    }

    mutating func accept(_ alert: DesktopAlert) -> String? {
        guard isPending(alert) else { return alert.id }
        cancel(alert)
        return displayed.updateValue(alert.id, forKey: Session(alert))
    }
}

final class DesktopAlerts: NSObject, UNUserNotificationCenterDelegate {
    private let center = UNUserNotificationCenter.current()
    private let sender: SocketSender
    private var ownership = AlertOwnership()

    init(sender: SocketSender) {
        self.sender = sender
        super.init()
        center.delegate = self
    }

    func receive(_ alert: DesktopAlert) {
        if alert.remove {
            ownership.withdraw(alert)
            clear(alert.id)
            reply(alert.id, "removed")
            return
        }
        if ownership.isDisplayed(alert) {
            reply(alert.id, "accepted")
            return
        }
        guard !ownership.isPending(alert) else { return }
        ownership.begin(alert)
        Task { @MainActor in
            do {
                guard try await center.requestAuthorization(options: [.alert, .sound]) else {
                    ownership.cancel(alert)
                    reply(alert.id, "denied")
                    return
                }
                guard ownership.isPending(alert) else { return }
                let content = UNMutableNotificationContent()
                content.title = alert.title
                content.body = alert.body
                content.userInfo = ["id": alert.id]
                if alert.sound != "silent" {
                    content.sound = UNNotificationSound(named: .init(alert.sound + ".aiff"))
                }
                try await center.add(UNNotificationRequest(identifier: alert.id, content: content, trigger: nil))
                if let removed = ownership.accept(alert) { clear(removed) }
                if ownership.isDisplayed(alert) { reply(alert.id, "accepted") }
            } catch {
                NSLog("Desktop notification failed: %@", error.localizedDescription)
                ownership.cancel(alert)
                reply(alert.id, "failed")
            }
        }
    }

    private func clear(_ id: String) {
        center.removePendingNotificationRequests(withIdentifiers: [id])
        center.removeDeliveredNotifications(withIdentifiers: [id])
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
