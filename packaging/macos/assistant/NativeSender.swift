import AppKit
import ApplicationServices
import CryptoKit
import Darwin

// Shared by the desktop app and standalone helper. No shell execution or osascript.
final class NativeSender {
    let root: URL
    let fm = FileManager.default
    private var controlDeadline = TimeInterval.infinity
    private var incompleteScan = false
    private var clock: TimeInterval { ProcessInfo.processInfo.systemUptime }
    private func boundAX(_ element: AXUIElement) -> Bool {
        let remaining = controlDeadline - clock
        guard remaining > 0 else { return false }
        return AXUIElementSetMessagingTimeout(element, Float(min(1, remaining))) == .success
    }
    init(deployment: String) throws {
        guard ["desktop", "helper"].contains(deployment) else { throw NativeError.invalidRequest }
        root = fm.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/FeiyuWorkbench/NativeSend/" + deployment)
        try fm.createDirectory(at: root, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        var info = stat()
        guard lstat(root.path, &info) == 0, info.st_uid == getuid(), (info.st_mode & S_IFMT) == S_IFDIR else { throw NativeError.invalidRequest }
        guard chmod(root.path, 0o700) == 0 else { throw NativeError.invalidRequest }
        for name in ["requests", "receipts", "claims", "probes"] {
            let dir = root.appendingPathComponent(name)
            try fm.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            guard lstat(dir.path, &info) == 0, info.st_uid == getuid(), (info.st_mode & S_IFMT) == S_IFDIR,
                  info.st_mode & 0o077 == 0 else { throw NativeError.invalidRequest }
        }
    }
    enum NativeError: Error { case invalidRequest }
    func status() -> [String: Any] {
        return ["protocolVersion": 2, "bundleIdentifier": Bundle.main.bundleIdentifier ?? "",
                "appPath": Bundle.main.bundlePath, "pid": getpid(), "parentPid": getppid(),
                "accessibilityTrusted": AXIsProcessTrusted(), "verified": false,
                "windowCount": NSApp.windows.count, "timestamp": Date().timeIntervalSince1970]
    }
    func write(_ result: [String: Any], name: String) throws {
        let data = try JSONSerialization.data(withJSONObject: result, options: [.sortedKeys, .prettyPrinted])
        let url = root.appendingPathComponent("receipts/" + name + ".json")
        try data.write(to: url, options: [.atomic])
        chmod(url.path, 0o600)
    }
    func authorize() {
        let options = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
        _ = AXIsProcessTrustedWithOptions(options)
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility") {
            NSWorkspace.shared.open(url)
        }
    }
    func reveal() { NSWorkspace.shared.activateFileViewerSelecting([Bundle.main.bundleURL]) }
    static func digest(_ text: String) -> String {
        SHA256.hash(data: Data(text.utf8)).map { String(format: "%02x", $0) }.joined()
    }
    func activeSession() -> Bool {
        guard let session = CGSessionCopyCurrentDictionary() as? [String: Any],
              session[kCGSessionOnConsoleKey as String] as? Bool == true,
              session[kCGSessionLoginDoneKey as String] as? Bool == true else { return false }
        return session["CGSSessionScreenIsLocked"] as? Bool != true
    }
    func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
        guard boundAX(element) else { incompleteScan = true; return nil }
        var value: CFTypeRef?
        let error = AXUIElementCopyAttributeValue(element, name as CFString, &value)
        if !SendPolicy.completeRead(success: error == .success,
            missing: error == .attributeUnsupported || error == .noValue,
            optional: name != kAXRoleAttribute && name != kAXEnabledAttribute && name != kAXWindowsAttribute) {
            incompleteScan = true
        }
        guard error == .success else { return nil }
        return value
    }
    func focusedComposer(_ app: NSRunningApplication, prompt: String) -> String? {
        let element = AXUIElementCreateApplication(app.processIdentifier)
        guard let focused = attribute(element, kAXFocusedUIElementAttribute), CFGetTypeID(focused) == AXUIElementGetTypeID() else { return "composer_unavailable" }
        let input = unsafeBitCast(focused, to: AXUIElement.self)
        return SendPolicy.blockReason(bundle: app.bundleIdentifier ?? "",
            role: attribute(input, kAXRoleAttribute) as? String ?? "",
            value: attribute(input, kAXValueAttribute) as? String ?? "",
            prompt: prompt, activeSession: activeSession())
    }
    func element(_ parent: AXUIElement, _ name: String) -> AXUIElement? {
        guard let value = attribute(parent, name), CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
        return unsafeBitCast(value, to: AXUIElement.self)
    }
    func descendants(_ root: AXUIElement) -> [AXUIElement]? {
        var pending = [root], found: [AXUIElement] = []
        while let item = pending.popLast() {
            guard clock < controlDeadline, found.count < 3000 else { return nil }
            found.append(item)
            let children = attribute(item, kAXChildrenAttribute)
            guard !incompleteScan else { return nil }
            if let children = children {
                guard let elements = children as? [AXUIElement] else { incompleteScan = true; return nil }
                pending.append(contentsOf: elements)
            }
        }
        return found
    }
    func isSendButton(_ item: AXUIElement) -> Bool {
        guard attribute(item, kAXRoleAttribute) as? String == "AXButton" else { return false }
        let label = (attribute(item, kAXTitleAttribute) as? String).flatMap { $0.isEmpty ? nil : $0 }
            ?? attribute(item, kAXDescriptionAttribute) as? String ?? ""
        guard label == "发送" else { return false }
        guard boundAX(item) else { incompleteScan = true; return false }
        var names: CFArray?
        guard AXUIElementCopyActionNames(item, &names) == .success else { incompleteScan = true; return false }
        return SendPolicy.canPress(role: attribute(item, kAXRoleAttribute) as? String ?? "",
            label: label, enabled: attribute(item, kAXEnabledAttribute) as? Bool ?? false,
            actions: names as? [String] ?? [])
    }
    // Restrict the control to the same small composer subtree, not another window or artifact.
    func submitControl(_ app: NSRunningApplication, prompt: String) -> (AXUIElement, AXUIElement)? {
        incompleteScan = false
        let application = AXUIElementCreateApplication(app.processIdentifier)
        guard let windows = attribute(application, kAXWindowsAttribute) as? [AXUIElement] else { return nil }
        var nodes: [AXUIElement] = []
        for window in windows {
            guard let children = descendants(window), nodes.count + children.count <= 3000 else { return nil }
            nodes += children
        }
        let inputs = nodes.filter {
            ["AXTextArea", "AXTextField"].contains(attribute($0, kAXRoleAttribute) as? String ?? "") &&
            attribute($0, kAXValueAttribute) as? String == prompt
        }
        guard !incompleteScan, inputs.count == 1 else { return nil }
        var parent = inputs[0]
        for _ in 0..<4 {
            guard let next = element(parent, kAXParentAttribute),
                  attribute(next, kAXRoleAttribute) as? String != "AXWindow" else { return nil }
            parent = next
            guard let siblings = descendants(parent) else { return nil }
            let buttons = siblings.filter { isSendButton($0) }
            if incompleteScan || buttons.count > 1 { return nil }
            if let button = buttons.first { return (inputs[0], button) }
        }
        return nil
    }
    func submit(requestID: String) throws -> [String: Any] {
        guard UUID(uuidString: requestID) != nil else { throw NativeError.invalidRequest }
        let url = root.appendingPathComponent("requests/" + requestID.lowercased() + ".json")
        let fd = open(url.path, O_RDONLY | O_NOFOLLOW)
        guard fd >= 0 else { throw NativeError.invalidRequest }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_uid == getuid(), info.st_mode & S_IFMT == S_IFREG,
              info.st_nlink == 1, info.st_mode & 0o077 == 0, info.st_size < 65536 else { throw NativeError.invalidRequest }
        guard let data = try handle.read(upToCount: 65536),
              let request = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              let taskID = request["taskID"] as? String, UUID(uuidString: taskID) != nil,
              let issuedAt = request["issuedAt"] as? Double,
              Date().timeIntervalSince1970 - issuedAt >= -5, Date().timeIntervalSince1970 - issuedAt < 60,
              let prompt = request["prompt"] as? String, !prompt.isEmpty,
              request["promptHash"] as? String == Self.digest(prompt),
              let cwd = request["cwd"] as? String, cwd.hasPrefix("/"), fm.fileExists(atPath: cwd) else { throw NativeError.invalidRequest }
        var result: [String: Any] = ["requestID": requestID, "taskID": taskID, "promptHash": Self.digest(prompt), "state": "blocked", "timestamp": Date().timeIntervalSince1970]
        result["protocolVersion"] = 2
        var stages: [[String: Any]] = []
        func stage(_ name: String) {
            stages.append(["stage": name, "timestamp": Date().timeIntervalSince1970])
            result["stages"] = stages
        }
        func blocked(_ code: String) -> [String: Any] { result["code"] = code; return result }
        guard AXIsProcessTrusted() else { return blocked("permission_required") }
        guard activeSession() else { return blocked("session_inactive") }
        // Claim before the deep link as well: opening a duplicate must not replace a draft.
        guard try SendPolicy.claim(taskID: taskID, directory: root.appendingPathComponent("claims")) else { return blocked("send_uncertain") }
        stage("claim_acquired")
        var uri = URLComponents()
        uri.scheme = "workbuddy"; uri.host = "task"
        uri.queryItems = [URLQueryItem(name: "action", value: "start"), URLQueryItem(name: "prompt", value: prompt), URLQueryItem(name: "cwd", value: cwd)]
        guard let target = uri.url, target.absoluteString.utf8.count <= 6000 else { return blocked("prompt_too_long") }
        // Deep-linking a cold Electron process can race accessibility initialization.
        // Launch the application first; share one bounded budget with control readiness.
        let deadline = clock + 30
        controlDeadline = deadline
        guard let appURL = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.tencent.workbuddy.mac") else {
            return blocked("assistant_unavailable")
        }
        stage("application_launch")
        var launched: NSRunningApplication?
        var launchFailed = false
        let configuration = NSWorkspace.OpenConfiguration()
        configuration.activates = true
        NSWorkspace.shared.openApplication(at: appURL, configuration: configuration) { app, error in
            DispatchQueue.main.async {
                launched = app
                launchFailed = error != nil
            }
        }
        let launchReady = SendPolicy.waitUntilReady(deadline: deadline,
            now: { self.clock },
            tick: { RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.2)) },
            check: { launchFailed || !self.activeSession() ||
                (launched?.isFinishedLaunching == true && launched?.isTerminated == false) })
        guard activeSession() else { return blocked("session_inactive") }
        guard launchReady, !launchFailed, let running = launched,
              running.isFinishedLaunching, !running.isTerminated else { return blocked("assistant_unavailable") }
        stage("application_ready")
        guard NSWorkspace.shared.open(target) else { return blocked("assistant_unavailable") }
        stage("launch")
        var matchedInput = false
        var initialized = false
        var readiness = ComposerReadiness()
        var previousControl: (AXUIElement, AXUIElement)?
        func targetValid() -> Bool {
            SendPolicy.matchesTarget(bundle: running.bundleIdentifier ?? "",
                pid: running.processIdentifier, expectedPID: running.processIdentifier,
                terminated: running.isTerminated)
        }
        while clock < deadline {
            RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.2))
            guard activeSession() else { return blocked("session_inactive") }
            guard targetValid() else { return blocked("target_changed") }
            if !initialized {
                var attempts = 0
                let error = SendPolicy.initializeAccessibility(deadline: deadline,
                    now: { self.clock },
                    tick: { RunLoop.current.run(until: Date(timeIntervalSinceNow: min(0.2, max(0, deadline - self.clock)))) },
                    valid: { self.activeSession() && targetValid() },
                    attempt: {
                        attempts += 1
                        let application = AXUIElementCreateApplication(running.processIdentifier)
                        guard self.boundAX(application) else { return AXError.failure.rawValue }
                        let error = AXUIElementSetAttributeValue(application, "AXManualAccessibility" as CFString, kCFBooleanTrue)
                        result["accessibilityInitResult"] = error.rawValue
                        result["accessibilityInitAttempts"] = attempts
                        stage("accessibility_init")
                        return error.rawValue
                    })
                guard activeSession() else { return blocked("session_inactive") }
                guard targetValid() else { return blocked("target_changed") }
                guard error == AXError.success.rawValue else { return blocked("accessibility_init_failed") }
                initialized = true
                continue
            }
            guard let control = submitControl(running, prompt: prompt) else {
                previousControl = nil
                _ = readiness.observe(matches: false, now: clock)
                continue
            }
            if !matchedInput { stage("input_match"); matchedInput = true }
            if let previous = previousControl,
               (!CFEqual(previous.0, control.0) || !CFEqual(previous.1, control.1)) {
                _ = readiness.observe(matches: false, now: clock)
            }
            previousControl = control
            guard readiness.observe(matches: true, now: clock) else { continue }
            stage("control_ready")
            guard targetValid(), activeSession(), let verified = submitControl(running, prompt: prompt),
                  CFEqual(control.0, verified.0), CFEqual(control.1, verified.1) else { return blocked("target_changed") }
            stage("submit_action")
            result["state"] = "submit_attempted"
            // Persist intent before AXPress. A crash must never authorize another action.
            try write(result, name: requestID)
            RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.001))
            guard boundAX(control.1), SendPolicy.canSubmit(now: clock, deadline: deadline,
                targetMatches: targetValid(),
                active: activeSession()) else {
                result["state"] = "blocked"
                return blocked(clock >= deadline ? "send_control_unavailable" : "target_changed")
            }
            result["targetActiveBeforeAction"] = running.isActive
            result["frontBeforeAction"] = NSWorkspace.shared.frontmostApplication?.bundleIdentifier ?? ""
            let action = AXUIElementPerformAction(control.1, kAXPressAction as CFString)
            result["frontAfterAction"] = NSWorkspace.shared.frontmostApplication?.bundleIdentifier ?? ""
            result["actionResult"] = action.rawValue
            result["state"] = action == .success ? "action_posted" : "send_uncertain"
            result["code"] = "send_uncertain"
            return result
        }
        return blocked("send_control_unavailable")
    }
    func probe() throws -> String {
        let id = UUID().uuidString.lowercased()
        let cwd = root.appendingPathComponent("probes/" + id)
        try fm.createDirectory(at: cwd, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        let prompt = "This is a harmless automatic submission test. Do not use tools, read or write files, or run commands. Reply only: WB_NATIVE_SEND_OK_" + id
        let request: [String: Any] = ["taskID": id, "issuedAt": Date().timeIntervalSince1970, "cwd": cwd.path, "prompt": prompt, "promptHash": Self.digest(prompt)]
        let url = root.appendingPathComponent("requests/" + id + ".json")
        try JSONSerialization.data(withJSONObject: request).write(to: url, options: .atomic)
        chmod(url.path, 0o600)
        try write(submit(requestID: id), name: id)
        return id
    }
}
