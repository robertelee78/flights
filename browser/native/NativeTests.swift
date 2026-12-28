import Foundation

@main
struct NativeTests {
    static func main() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        var time: TimeInterval = 1000
        let file = directory.appendingPathComponent("pending.json")
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let bridge = Bridge(directory: directory, build: "active")
        let id = UUID()
        let probe = ["action": "bridge-check", "id": id.uuidString]
        precondition(bridge.acknowledge(probe) == "denied")
        try bridge.begin(id)
        precondition(bridge.pendingChecks() == [id.uuidString])
        precondition(Bridge(directory: directory, build: "old").pendingChecks().isEmpty)
        precondition(Bridge(directory: directory, build: "old").acknowledge(probe) == "denied")
        precondition(bridge.acknowledge(probe) == "answered")
        precondition(bridge.pendingChecks().isEmpty)
        precondition(bridge.acknowledge(probe) == "denied")
        bridge.clear(id)
        precondition(!FileManager.default.fileExists(atPath: bridge.file(id, "answered").path))
        let store = BindingStore(file: file, now: { time })
        let otherProcess = BindingStore(file: file, now: { time })
        let delta = "https://www.delta.com"
        let virgin = "https://www.virginatlantic.com"
        let a = "10000000-0000-4000-8000-000000000001"
        let b = "10000000-0000-4000-8000-000000000002"
        func request(_ action: String, _ site: String = "https://www.delta.com", _ tab: Any = 1, _ nonce: String = "10000000-0000-4000-8000-000000000001") -> [String: Any] {
            ["action": action, "site": site, "tab": tab, "nonce": nonce]
        }
        func check(_ actual: String, _ expected: String) {
            precondition(actual == expected, "expected \(expected), got \(actual)")
        }
        check(store.handle(request("start")), "pending")
        check(otherProcess.handle(request("start", delta, 2, b)), "busy")
        check(store.handle(request("start", virgin, 2, b)), "pending")
        check(store.handle(request("confirm", delta, 2, a)), "denied")
        check(store.handle(request("confirm", delta, 1, b)), "denied")
        check(otherProcess.handle(request("confirm")), "confirmed")
        check(store.handle(request("confirm")), "denied")
        check(store.handle(request("mismatch", virgin, 2, b)), "mismatch")
        check(store.handle(request("mismatch", virgin, 2, b)), "denied")
        check(store.handle(request("start")), "pending")
        check(store.handle(request("cancel")), "cancelled")
        check(store.handle(request("cancel")), "denied")
        check(store.handle(request("start")), "pending")
        time += 300
        check(store.handle(request("confirm")), "expired")
        check(store.handle(request("confirm")), "denied")
        check(store.handle(request("start")), "pending")
        check(store.handle(request("start", "https://www.delta.com/")), "denied")
        check(store.handle(request("start", delta, true)), "denied")
        check(store.handle(request("start", delta, 1.5)), "denied")
        check(store.handle(request("start", delta, 0)), "denied")
        check(store.handle(request("start", delta, 1, "not-a-uuid")), "denied")
        var extra = request("confirm")
        extra["extra"] = "data"
        check(store.handle(extra), "denied")
        check(store.handle(nil), "denied")
        check(store.handle(request("cancel")), "cancelled")
        let lock = NSLock()
        var results: [String] = []
        DispatchQueue.concurrentPerform(iterations: 20) { index in
            let contender = BindingStore(file: file, now: { time })
            let nonce = String(format: "20000000-0000-4000-8000-%012d", index)
            let result = contender.handle(["action": "start", "site": delta, "tab": index + 1, "nonce": nonce])
            lock.lock()
            results.append(result)
            lock.unlock()
        }
        precondition(results.filter { $0 == "pending" }.count == 1)
        precondition(results.filter { $0 == "busy" }.count == 19)
        try Data("invalid".utf8).write(to: file)
        check(store.handle(request("start")), "denied")
        print("Native transition tests passed")
    }
}
