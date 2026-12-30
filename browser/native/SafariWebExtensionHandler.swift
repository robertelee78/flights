import Foundation
import SafariServices

final class SafariWebExtensionHandler: NSObject, NSExtensionRequestHandling {
    private func handle(_ input: [String: Any], profile: BrowserProfile?) throws -> [String: Any] {
        guard let bridge = Bridge.current(), let action = input["action"] as? String else { return ["status": "denied"] }
        let access = SiteAccess(bridge: bridge)
        switch action {
        case "bridge-ready":
            return ["status": "ready", "checks": bridge.pendingChecks()]
        case "resolve":
            // A diagnostic is separate from a site request. It never checks out
            // site authority, opens a tab, or requires profile identification.
            if let raw = input["id"] as? String, let id = UUID(uuidString: raw),
               bridge.isCheck(id), input.count == 2 {
                let result = profile == nil ? "profile-unavailable" : "profile-available"
                try Data(result.utf8).write(to: bridge.file(id, "result"), options: .withoutOverwriting)
                return ["status": bridge.acknowledge(["action": "bridge-check", "id": raw])]
            }
            return try access.route(input, profile: profile)
        case "enroll", "revoke", "status":
            return ["status": try access.preference(input, profile: profile)]
        case "remember":
            return ["status": try access.remember(input, profile: profile)]
        case "claim", "unavailable", "opened", "failed", "observed", "control-visible", "auth-required", "ambiguous", "off-origin", "unavailable-control", "research-account", "researched", "unsupported":
            return try access.route(input, profile: profile)
        default: return ["status": "denied"]
        }
    }

    func beginRequest(with context: NSExtensionContext) {
        let request = context.inputItems.first as? NSExtensionItem
        var input = request?.userInfo?[SFExtensionMessageKey] as? [String: Any] ?? [:]
        let instance = (input.removeValue(forKey: "instance") as? String).flatMap(UUID.init(uuidString:))
        var profile: BrowserProfile?
        if #available(macOS 14, *), let instance {
            let system = request?.userInfo?[SFExtensionProfileKey]
            if system == nil || system is UUID {
                profile = BrowserProfile(instance: instance, system: system as? UUID)
            }
        }
        let reply = (try? handle(input, profile: profile)) ?? ["status": "denied"]
        let response = NSExtensionItem()
        response.userInfo = [SFExtensionMessageKey: reply]
        context.completeRequest(returningItems: [response], completionHandler: nil)
    }
}
