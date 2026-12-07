import Foundation
import Darwin

enum NativeSendCommand: Equatable {
    case status, authorize, reveal, probe, submit(String)
    static func parse(_ args: [String]) -> NativeSendCommand? {
        if args.count == 2, args[0] == "--submit", UUID(uuidString: args[1]) != nil { return .submit(args[1].lowercased()) }
        guard args.count == 1 else { return nil }
        switch args[0] {
        case "--status": return .status
        case "--authorize": return .authorize
        case "--reveal": return .reveal
        case "--probe": return .probe
        default: return nil
        }
    }
}

struct ComposerReadiness {
    private var matchingSince: TimeInterval?
    mutating func observe(matches: Bool, now: TimeInterval) -> Bool {
        guard matches else { matchingSince = nil; return false }
        if matchingSince == nil { matchingSince = now }
        return now - matchingSince! >= 5
    }
}

enum SendPolicy {
    // Retry only transient AX messaging failures, never submission actions.
    // -25204 is kAXErrorCannotComplete (busy/unresponsive target).
    static func initializeAccessibility(deadline: TimeInterval, now: () -> TimeInterval,
                                        tick: () -> Void, valid: () -> Bool,
                                        attempt: () -> Int32) -> Int32 {
        var result: Int32 = -25204
        while now() < deadline && valid() {
            result = attempt()
            if result != -25204 { return result }
            tick()
        }
        return result
    }
    static func completeRead(success: Bool, missing: Bool, optional: Bool) -> Bool {
        success || (missing && optional)
    }
    static func matchesTarget(bundle: String, pid: pid_t, expectedPID: pid_t, terminated: Bool) -> Bool {
        bundle == "com.tencent.workbuddy.mac" && pid == expectedPID && !terminated
    }
    static func canSubmit(now: TimeInterval, deadline: TimeInterval, targetMatches: Bool, active: Bool) -> Bool {
        now < deadline && targetMatches && active
    }
    static func waitUntilReady(deadline: TimeInterval, now: () -> TimeInterval,
                               tick: () -> Void, check: () -> Bool) -> Bool {
        while now() < deadline {
            if check() { return true }
            tick()
        }
        return false
    }
    static func canPress(role: String, label: String, enabled: Bool, actions: [String]) -> Bool {
        role == "AXButton" && label == "发送" && enabled && actions.contains("AXPress")
    }
    static func blockReason(bundle: String, role: String, value: String, prompt: String, activeSession: Bool) -> String? {
        guard activeSession else { return "session_inactive" }
        guard bundle == "com.tencent.workbuddy.mac" else { return "target_changed" }
        guard ["AXTextArea", "AXTextField"].contains(role) else { return "composer_unavailable" }
        guard !prompt.isEmpty, value == prompt else { return "draft_mismatch" }
        return nil
    }

    // Persist BEFORE posting. An interrupted send is uncertain, never retried blindly.
    static func claim(taskID: String, directory: URL) throws -> Bool {
        guard UUID(uuidString: taskID) != nil else {
            throw NSError(domain: "NativeSend", code: 1, userInfo: [NSLocalizedDescriptionKey: "Invalid task ID"])
        }
        let path = directory.appendingPathComponent(taskID.lowercased() + ".claim").path
        let fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, mode_t(0o600))
        if fd < 0 {
            if errno == EEXIST { return false }
            throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
        }
        defer { close(fd) }
        guard fsync(fd) == 0 else { throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno)) }
        return true
    }
}
