import Foundation
import PetCore
import Testing
@testable import PetOverlay

struct DesktopAlertsTests {
    private func alert(_ id: String, harness: String = "codex") throws -> DesktopAlert {
        let json = #"{"id":"\#(id)","harness":"\#(harness)","session":"thread","title":"","body":"","sound":"Ping","remove":false}"#
        return try JSONDecoder().decode(DesktopAlert.self, from: Data(json.utf8))
    }

    @Test func failedReplacementKeepsResult() throws {
        var ownership = AlertOwnership()
        let result = try alert("result")
        let prompt = try alert("prompt")
        ownership.begin(result)
        let removed = ownership.accept(result)
        #expect(removed == nil)
        ownership.begin(prompt)
        ownership.cancel(prompt)
        ownership.withdraw(prompt)
        #expect(ownership.isDisplayed(result))
        #expect(!ownership.isPending(prompt))
    }

    @Test func lateDeliveryClearsOnlyTheWithdrawnRequest() throws {
        var ownership = AlertOwnership()
        let prompt = try alert("prompt")
        let result = try alert("result")
        ownership.begin(prompt)
        ownership.withdraw(prompt)
        ownership.begin(result)
        _ = ownership.accept(result)
        let removed = ownership.accept(prompt)
        #expect(removed == prompt.id)
        #expect(ownership.isDisplayed(result))
    }

    @Test func replacementOnlyClearsTheSameConversation() throws {
        var ownership = AlertOwnership()
        let first = try alert("first")
        let other = try alert("other", harness: "claude")
        let next = try alert("next")
        for item in [first, other, next] {
            ownership.begin(item)
            let removed = ownership.accept(item)
            #expect(removed == (item.id == next.id ? first.id : nil))
        }
        ownership.withdraw(first)
        #expect(ownership.isDisplayed(next))
        #expect(ownership.isDisplayed(other))
    }
}
