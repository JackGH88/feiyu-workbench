import AppKit

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
do {
    let sender = try NativeSender(deployment: "helper")
    let args = Array(CommandLine.arguments.dropFirst())
    switch args.first {
    case "--status": break
    case "--authorize": sender.authorize()
    case "--reveal": sender.reveal()
    case "--probe":
        let id = try sender.probe()
        try sender.write(["requestID": id], name: "last-probe")
    case "--submit":
        guard args.count == 2 else { throw NativeSender.NativeError.invalidRequest }
        try sender.write(sender.submit(requestID: args[1]), name: args[1].lowercased())
    case nil:
        let alert = NSAlert()
        alert.messageText = "开启 WorkBuddy 自动发送"
        alert.informativeText = "请在辅助功能中开启“工作台助手”。此版本用于本机验证；授权后仍需验证自动发送，尚未启用定时任务。"
        alert.addButton(withTitle: "前往授权")
        alert.addButton(withTitle: "稍后")
        app.activate(ignoringOtherApps: true)
        if alert.runModal() == .alertFirstButtonReturn { sender.authorize() }
    default: throw NativeSender.NativeError.invalidRequest
    }
    try sender.write(sender.status(), name: "status")
} catch {
    fputs("Native send request failed: \(error)\n", stderr)
    exit(1)
}
