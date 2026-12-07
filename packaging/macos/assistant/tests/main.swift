import Foundation

func expect(_ value: Bool, _ name: String) {
    if !value { print("FAIL: " + name); exit(1) }
}
let prompt = "Harmless test\nReply only OK"
expect(SendPolicy.blockReason(bundle: "com.tencent.workbuddy.mac", role: "AXTextArea", value: prompt, prompt: prompt, activeSession: true) == nil, "matching composer should be allowed")
expect(SendPolicy.blockReason(bundle: "com.apple.Terminal", role: "AXTextArea", value: prompt, prompt: prompt, activeSession: true) != nil, "never send into another app")
expect(SendPolicy.blockReason(bundle: "com.tencent.workbuddy.mac", role: "AXTextArea", value: "other draft", prompt: prompt, activeSession: true) != nil, "never send a mismatched draft")
expect(SendPolicy.blockReason(bundle: "com.tencent.workbuddy.mac", role: "AXButton", value: prompt, prompt: prompt, activeSession: true) != nil, "require focused editable composer")
expect(SendPolicy.blockReason(bundle: "com.tencent.workbuddy.mac", role: "AXTextArea", value: prompt, prompt: prompt, activeSession: false) != nil, "never send while locked or session inactive")
let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
defer { try? FileManager.default.removeItem(at: root) }
let id = UUID().uuidString
expect(try SendPolicy.claim(taskID: id, directory: root), "first claim")
expect(try !SendPolicy.claim(taskID: id, directory: root), "duplicate in same process")
expect(try !SendPolicy.claim(taskID: id, directory: root), "persistent duplicate")
do {
    _ = try SendPolicy.claim(taskID: "../escape", directory: root)
    fatalError("path traversal accepted")
} catch {}
print("Native send policy: 8 checks passed")
var readiness = ComposerReadiness()
expect(!readiness.observe(matches: true, now: 0), "prefill alone is not ready")
expect(!readiness.observe(matches: true, now: 1), "do not submit during async prefill")
expect(!readiness.observe(matches: false, now: 1.5), "reset on changed composer")
expect(!readiness.observe(matches: true, now: 2), "must stabilize again")
expect(!readiness.observe(matches: true, now: 4), "two seconds is insufficient after a composer change")
expect(readiness.observe(matches: true, now: 7), "continuously ready composer can submit")
print("Composer readiness: 5 checks passed")
expect(NativeSendCommand.parse(["--status"]) == .status, "status command")
expect(NativeSendCommand.parse(["--submit", "../escape"]) == nil, "reject unsafe request identifier")
expect(NativeSendCommand.parse(["--status", "ignored"]) == nil, "reject unexpected args")
expect(NativeSendCommand.parse(["--shell", "whoami"]) == nil, "never accept shell commands")
print("Native command policy: 4 checks passed")
expect(SendPolicy.canPress(role: "AXButton", label: "发送", enabled: true, actions: ["AXPress"]), "enabled send button")
expect(!SendPolicy.canPress(role: "AXButton", label: "发送", enabled: false, actions: ["AXPress"]), "disabled send control must wait")
expect(!SendPolicy.canPress(role: "AXButton", label: "重新发送", enabled: true, actions: ["AXPress"]), "not a retry control")
expect(!SendPolicy.canPress(role: "AXButton", label: "发送", enabled: true, actions: []), "require supported native action")

var clock: TimeInterval = 0
var checks = 0
let ready = SendPolicy.waitUntilReady(deadline: 3, now: { clock }, tick: { clock += 1 }, check: {
    checks += 1
    return clock >= 2
})
expect(ready && clock == 2 && checks == 3, "wait for launch completion before progressing")
clock = 0
expect(!SendPolicy.waitUntilReady(deadline: 3, now: { clock }, tick: { clock += 1 }, check: { false }), "launch timeout fails closed")
expect(clock == 3, "bounded launch wait")
print("Launch readiness checks passed")
expect(SendPolicy.canSubmit(now: 29, deadline: 30, targetMatches: true, active: true), "ready before deadline")
expect(!SendPolicy.canSubmit(now: 30, deadline: 30, targetMatches: true, active: true), "no late submission")
expect(!SendPolicy.canSubmit(now: 29, deadline: 30, targetMatches: false, active: true), "no submission after target identity change")
expect(!SendPolicy.canSubmit(now: 29, deadline: 30, targetMatches: true, active: false), "no submission after lock")
expect(SendPolicy.matchesTarget(bundle: "com.tencent.workbuddy.mac", pid: 42, expectedPID: 42, terminated: false), "background target identity does not depend on foreground app")
expect(!SendPolicy.matchesTarget(bundle: "com.apple.finder", pid: 42, expectedPID: 42, terminated: false), "other application is never a send target")
expect(!SendPolicy.matchesTarget(bundle: "com.tencent.workbuddy.mac", pid: 43, expectedPID: 42, terminated: false), "replacement process must not receive old request")
expect(!SendPolicy.matchesTarget(bundle: "com.tencent.workbuddy.mac", pid: 42, expectedPID: 42, terminated: true), "terminated target is invalid")
expect(!SendPolicy.completeRead(success: false, missing: false, optional: true), "unreadable second window must invalidate uniqueness")
expect(!SendPolicy.completeRead(success: false, missing: false, optional: false), "unreadable competing control must invalidate uniqueness")
expect(SendPolicy.completeRead(success: false, missing: true, optional: true), "legitimate leaf has no children")
expect(!SendPolicy.completeRead(success: false, missing: true, optional: false), "missing required role must fail closed")

clock = 0
var initAttempts = 0
let recovered = SendPolicy.initializeAccessibility(deadline: 3, now: { clock }, tick: { clock += 1 }, valid: { true }, attempt: {
    initAttempts += 1
    return initAttempts < 3 ? -25204 : 0
})
expect(recovered == 0 && initAttempts == 3, "transient initialization recovers within budget")
clock = 0; initAttempts = 0
let exhausted = SendPolicy.initializeAccessibility(deadline: 3, now: { clock }, tick: { clock += 1 }, valid: { true }, attempt: {
    initAttempts += 1; return -25204
})
expect(exhausted == -25204 && initAttempts == 3 && clock == 3, "persistent failure stops at deadline")
clock = 0; initAttempts = 0
let permanent = SendPolicy.initializeAccessibility(deadline: 3, now: { clock }, tick: { clock += 1 }, valid: { true }, attempt: {
    initAttempts += 1; return -25205
})
expect(permanent == -25205 && initAttempts == 1, "unsupported AX attribute is not retried")
clock = 0; initAttempts = 0
_ = SendPolicy.initializeAccessibility(deadline: 3, now: { clock }, tick: { clock += 1 }, valid: { clock < 1 }, attempt: {
    initAttempts += 1; return -25204
})
expect(initAttempts == 1, "target change or locked session stops retries")
clock = 3; initAttempts = 0
_ = SendPolicy.initializeAccessibility(deadline: 3, now: { clock }, tick: { clock += 1 }, valid: { true }, attempt: {
    initAttempts += 1; return 0
})
expect(initAttempts == 0, "expired budget never starts an AX call")
expect(try !SendPolicy.claim(taskID: id, directory: root), "recovery never releases the persistent send claim")
print("Accessibility retry checks passed")
