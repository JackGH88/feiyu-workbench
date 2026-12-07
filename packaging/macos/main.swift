import AppKit
import WebKit
import Darwin

// WKWebView consumes mouse events even in visually empty page space. Route
// only the clear top strip to AppKit; the traffic lights and page stay native.
class WorkbenchApplication: NSApplication {
    override func sendEvent(_ event: NSEvent) {
        // Handle the application shortcut before WKWebView or an input method
        // can consume it. Keep other modifier combinations on the normal path.
        let modifiers = event.modifierFlags.intersection([.command,.control,.option,.shift])
        if event.type == .keyDown && modifiers == .command && event.charactersIgnoringModifiers?.lowercased() == "q" {
            terminate(nil)
            return
        }
        super.sendEvent(event)
    }
}

class WorkbenchWindow: NSWindow {
    func handleTitlebarDoubleClick() {
        switch UserDefaults.standard.string(forKey:"AppleActionOnDoubleClick")?.lowercased() {
        case "minimize": performMiniaturize(nil)
        case "none": break
        default: performZoom(nil)
        }
    }
    func isWindowDragPoint(_ point: NSPoint) -> Bool {
        guard !styleMask.contains(.fullScreen), attachedSheet == nil,
              let content = contentView else { return false }
        let local = content.convert(point, from:nil)
        return local.x >= 80 && local.x < content.bounds.width
            && local.y >= content.bounds.height - 28 && local.y < content.bounds.height
    }
    override func sendEvent(_ event: NSEvent) {
        if event.type == .leftMouseDown && isWindowDragPoint(event.locationInWindow) {
            if event.clickCount == 2 {handleTitlebarDoubleClick()}
            else {performDrag(with:event)}
            return
        }
        super.sendEvent(event)
    }
}

// Return sound delivery is independent of WKWebView visibility and JS timers.
final class ReturnSoundPlayer: NSObject, NSSoundDelegate {
    private var waiting: [(Bool) -> Void] = []
    private var completion: ((Bool) -> Void)?
    private var sound: NSSound?

    func play(_ finished: @escaping (Bool) -> Void) {
        waiting.append(finished)
        drain()
    }
    private func drain() {
        guard completion == nil, !waiting.isEmpty else { return }
        completion = waiting.removeFirst()
        sound = NSSound(named: NSSound.Name("Glass"))?.copy() as? NSSound
        sound?.delegate = self
        if sound?.play() != true { finish(false) }
    }
    func sound(_ sound: NSSound, didFinishPlaying flag: Bool) {
        guard self.sound === sound else { return }
        finish(flag)
    }
    private func finish(_ played: Bool) {
        let callback = completion
        sound?.delegate = nil; sound = nil; completion = nil
        callback?(played)
        // Preserve every completion; space consecutive chimes instead of dropping them.
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) { [weak self] in self?.drain() }
    }
}

final class ReturnSoundDelivery {
    private let base: URL
    private let instance: String
    private let player: ReturnSoundPlayer
    private var running = false
    private var generation = UUID()
    private var receipt: [String:String]?
    private var activity: NSObjectProtocol?

    init(base: URL, instance: String, player: ReturnSoundPlayer) {
        self.base = base; self.instance = instance; self.player = player
    }
    func start() {
        guard !running else { return }
        running = true; generation = UUID()
        activity = ProcessInfo.processInfo.beginActivity(options: .userInitiatedAllowingIdleSystemSleep, reason: "回传成功提示音")
        poll()
    }
    func stop() {
        running = false; generation = UUID()
        if let activity = activity { ProcessInfo.processInfo.endActivity(activity) }
        activity = nil
    }
    private func post(_ action: String, _ body: [String:String], _ completion: @escaping ([String:Any]?) -> Void) {
        let expected = generation
        var request = URLRequest(url: base.appendingPathComponent("api/return-notifications/" + action))
        request.httpMethod = "POST"; request.timeoutInterval = 5
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try? JSONSerialization.data(withJSONObject: body)
        URLSession.shared.dataTask(with: request) { [weak self] data, response, _ in
            DispatchQueue.main.async {
                guard let self = self, self.running, self.generation == expected else { return }
                let status = (response as? HTTPURLResponse)?.statusCode
                if status == 409 { completion(["expired": true]); return }
                guard status == 200, let data = data,
                      let result = (try? JSONSerialization.jsonObject(with: data)) as? [String:Any] else {
                    completion(nil); return
                }
                completion(result)
            }
        }.resume()
    }
    private func later() {
        let expected = generation
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in
            guard let self = self, self.running, self.generation == expected else { return }
            self.poll()
        }
    }
    private func acknowledge() {
        guard let receipt = receipt else { later(); return }
        post("ack", receipt) { [weak self] response in
            guard let self = self else { return }
            if response != nil { self.receipt = nil }
            self.later()
        }
    }
    private func poll() {
        guard running else { return }
        if receipt != nil { acknowledge(); return }
        post("claim", ["clientId": "desktop-" + instance, "desktopInstance": instance]) { [weak self] response in
            guard let self = self else { return }
            guard let item = response?["item"] as? [String:Any],
                  let id = item["id"] as? String, let token = item["token"] as? String else { self.later(); return }
            let expected = self.generation
            let identity = ["id": id, "token": token]
            self.player.play { [weak self] played in
                guard let self = self, self.running, self.generation == expected else { return }
                if played {
                    self.receipt = identity
                    self.acknowledge()
                } else {
                    self.post("release", identity) { [weak self] _ in self?.later() }
                }
            }
        }
    }
}

final class Desktop: NSObject, NSApplicationDelegate, NSWindowDelegate, NSMenuItemValidation, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate, WKScriptMessageHandlerWithReply {
    var window: NSWindow!
    var web: WKWebView!
    var server: Process?
    let returnSoundPlayer = ReturnSoundPlayer()
    var returnSoundDelivery: ReturnSoundDelivery?
    var launchID = UUID().uuidString
    var timer: Timer?
    var deadline = Date()
    var stopping = false
    var cleaning = false
    var cleanupWaiters: [(Bool) -> Void] = []
    var restarting = false
    var cleanupGrace: TimeInterval = 15
    var ready = false
    var startupFailure: [String:String]?
    var newerApplication: URL?
    var ownedGroup: pid_t?
    var processTimer: Timer?
    var ownedProcesses: [Int32:String] = [:]
    var errorBox: NSTextField!
    var statusView: NSView!
    let resources = Bundle.main.resourceURL!
    let base = URL(string: "http://127.0.0.1:18427")!
    let logs = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/FeiyuWorkbench")

    func applicationDidFinishLaunching(_ notification: Notification) {
        if let other = NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier!).first(where: {$0.processIdentifier != getpid()}) {
            other.activate(options: [.activateAllWindows, .activateIgnoringOtherApps])
            NSApp.terminate(nil); return
        }
        let menu = NSMenu()
        let appItem = NSMenuItem(); menu.addItem(appItem)
        let appMenu = NSMenu(); appItem.submenu = appMenu
        let browserItem = appMenu.addItem(withTitle:"在浏览器中打开", action:#selector(openInBrowser), keyEquivalent:"")
        browserItem.target = self
        appMenu.addItem(.separator())
        let quitItem = appMenu.addItem(withTitle:"退出飞鱼工作台", action:#selector(NSApplication.terminate(_:)), keyEquivalent:"q")
        quitItem.target = NSApp
        quitItem.keyEquivalentModifierMask = .command
        let windowItem = NSMenuItem(title:"窗口",action:nil,keyEquivalent:""); menu.addItem(windowItem)
        let windowMenu = NSMenu(title:"窗口"); windowItem.submenu = windowMenu
        windowMenu.addItem(withTitle:"关闭窗口",action:#selector(NSWindow.performClose(_:)),keyEquivalent:"w")
        windowMenu.addItem(withTitle:"最小化",action:#selector(NSWindow.performMiniaturize(_:)),keyEquivalent:"m")
        NSApp.windowsMenu = windowMenu
        let editItem = NSMenuItem(title:"编辑", action:nil, keyEquivalent:""); menu.addItem(editItem)
        let edit = NSMenu(title:"编辑"); editItem.submenu = edit
        for (title, action, key) in [("撤销", "undo:", "z"), ("剪切", "cut:", "x"), ("复制", "copy:", "c"), ("粘贴", "paste:", "v"), ("全选", "selectAll:", "a")] {
            edit.addItem(withTitle:title, action:Selector(action), keyEquivalent:key)
        }
        NSApp.mainMenu = menu
        configureWindow()
        restoreWindow()
        start()
    }
    func configureWindow() {
        window = WorkbenchWindow(contentRect:NSRect(x:0,y:0,width:1280,height:840), styleMask:[.titled,.closable,.miniaturizable,.resizable,.fullSizeContentView], backing:.buffered,defer:false)
        window.title = "飞鱼工作台"; window.minSize = NSSize(width:900,height:620)
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.titlebarSeparatorStyle = .none
        window.backgroundColor = NSColor(calibratedWhite:0.97,alpha:1)
        window.delegate = self
        window.center(); window.isReleasedWhenClosed = false
        let configuration = WKWebViewConfiguration()
        configuration.userContentController.addScriptMessageHandler(self, contentWorld:.page, name:"workbenchRestart")
        configuration.userContentController.addScriptMessageHandler(self, contentWorld:.page, name:"workbenchReturnSound")
        configuration.userContentController.addUserScript(WKUserScript(
            source: "window.WorkbenchNativeReturnNotifications = true;",
            injectionTime: .atDocumentStart, forMainFrameOnly: true))
        web = WKWebView(frame:window.contentView!.bounds, configuration:configuration)
        web.autoresizingMask = [.width,.height]
        web.navigationDelegate = self; web.uiDelegate = self
        window.contentView!.addSubview(web)

    }
    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        if message.name == "workbenchReturnSound" {
            guard message.frameInfo.isMainFrame,
                  let frameURL = message.frameInfo.request.url, local(frameURL),
                  let pageURL = web.url, local(pageURL), ready, !stopping, !restarting,
                  let body = message.body as? [String:String], body["type"] == "return-success" else {
                replyHandler(nil, "提示音请求无效。"); return
            }
            returnSoundPlayer.play { played in replyHandler(played, nil) }
            return
        }
        guard message.name == "workbenchRestart", message.frameInfo.isMainFrame,
              let frameURL = message.frameInfo.request.url, local(frameURL),
              let pageURL = web.url, local(pageURL), ready, !stopping, !restarting,
              let body = message.body as? [String:String],
              body["desktopInstance"] == launchID,
              let jobID = body["jobId"], let instanceID = body["instanceId"],
              let token = body["token"] else {
            replyHandler(nil, "重启请求无效或应用正在重启。"); return
        }
        let expected = launchID
        var request = URLRequest(url:base.appendingPathComponent("api/system/restart/status"))
        request.timeoutInterval = 5
        URLSession.shared.dataTask(with:request) { [weak self] data, response, _ in
            let value = data.flatMap {try? JSONSerialization.jsonObject(with:$0)} as? [String:Any]
            DispatchQueue.main.async {
                guard let self = self, self.launchID == expected, self.ready, !self.stopping,
                      !self.restarting, let currentURL = self.web.url, self.local(currentURL),
                      (response as? HTTPURLResponse)?.statusCode == 200,
                      value?["desktopInstance"] as? String == expected,
                      value?["instanceId"] as? String == instanceID,
                      value?["operationToken"] as? String == token,
                      let job = value?["job"] as? [String:Any],
                      job["id"] as? String == jobID, job["instanceId"] as? String == instanceID,
                      job["transport"] as? String == "desktop", job["forced"] as? Bool == true,
                      job["phase"] as? String == "starting" else {
                    replyHandler(nil, "重启记录已失效，请重新发起重启。"); return
                }
                replyHandler(["accepted":true], nil)
                self.retryStart()
            }
        }.resume()
    }
    func showStatus(_ text: String, failure: Bool = false) {
        statusView?.removeFromSuperview()
        let view = NSView(frame:window.contentView!.bounds); view.autoresizingMask = [.width,.height]
        view.wantsLayer = true; view.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor
        let icon = NSImageView(); icon.image = NSImage(contentsOf:resources.appendingPathComponent("workbench/static/images/feiyu-logo.png"))
        icon.setFrameSize(NSSize(width:64,height:64))
        icon.widthAnchor.constraint(equalToConstant:64).isActive = true; icon.heightAnchor.constraint(equalToConstant:64).isActive = true
        let outdated = failure && startupFailure?["code"] == "data_version_incompatible"
        let title = NSTextField(labelWithString:failure ? (outdated ? "请使用新版飞鱼工作台" : "暂时无法启动") : (restarting ? "正在重启应用…" : "正在启动飞鱼工作台"))
        title.font = .systemFont(ofSize:22,weight:.semibold)
        let message = NSTextField(wrappingLabelWithString:text); message.alignment = .center; message.textColor = .secondaryLabelColor
        message.preferredMaxLayoutWidth = 540
        let stack = NSStackView(views:[icon,title,message]); stack.orientation = .vertical; stack.spacing = 20
        if failure {
            let version = Bundle.main.object(forInfoDictionaryKey:"CFBundleShortVersionString") as? String ?? "未知"
            var context = "当前应用：\(version)\n当前位置：\(Bundle.main.bundleURL.path)"
            if let required = startupFailure?["requiredVersion"], !required.isEmpty {context += "\n数据要求：\(required) 或更新版本"}
            if let newer = newerApplication {context += "\n可用新版：\(newer.path)"}
            let location = NSTextField(wrappingLabelWithString:context)
            location.font = .systemFont(ofSize:12); location.isSelectable = true; location.preferredMaxLayoutWidth = 540
            stack.addArrangedSubview(location)
            let retry = NSButton(title:"重启应用",target:self,action:#selector(retryStart))
            let log = NSButton(title:"查看日志",target:self,action:#selector(openLogs))
            let buttons = NSStackView(views:[log])
            if newerApplication != nil {buttons.addArrangedSubview(NSButton(title:"打开新版",target:self,action:#selector(openNewerApplication)))}
            else if !outdated {buttons.addArrangedSubview(retry)}
            stack.addArrangedSubview(buttons)
        } else {
            let progress = NSProgressIndicator(); progress.style = .spinning; progress.startAnimation(nil); stack.addArrangedSubview(progress)
        }
        stack.translatesAutoresizingMaskIntoConstraints = false; view.addSubview(stack)
        NSLayoutConstraint.activate([stack.centerXAnchor.constraint(equalTo:view.centerXAnchor),stack.centerYAnchor.constraint(equalTo:view.centerYAnchor),stack.widthAnchor.constraint(lessThanOrEqualToConstant:560)])
        statusView = view; window.contentView!.addSubview(view)
    }
    var canOpenInBrowser: Bool {
        ready && server?.isRunning == true && !stopping && !restarting && !cleaning
    }
    func validateMenuItem(_ menuItem: NSMenuItem) -> Bool {
        if menuItem.action == #selector(openInBrowser) { return canOpenInBrowser }
        return true
    }
    @objc func openInBrowser() {
        guard canOpenInBrowser else { return }
        guard NSWorkspace.shared.open(base) else {
            restoreWindow()
            let alert = NSAlert()
            alert.messageText = "无法打开默认浏览器"
            alert.informativeText = "请检查系统默认浏览器设置，然后通过菜单重试。"
            alert.addButton(withTitle:"确定")
            alert.beginSheetModal(for:window)
            return
        }
    }
    @objc func openLogs() { try? FileManager.default.createDirectory(at:logs,withIntermediateDirectories:true); NSWorkspace.shared.open(logs) }
    func lifecycleLog(_ message: String) {
        try? FileManager.default.createDirectory(at:logs,withIntermediateDirectories:true)
        let url = logs.appendingPathComponent("lifecycle.log")
        if !FileManager.default.fileExists(atPath:url.path) {FileManager.default.createFile(atPath:url.path,contents:nil)}
        if let handle = try? FileHandle(forWritingTo:url) {
            handle.seekToEndOfFile()
            handle.write(Data("\(Date()) \(message)\n".utf8)); try? handle.close()
        }
    }
    func loadStartupFailure() {
        let path = logs.appendingPathComponent("startup-\(launchID).json")
        guard let data = try? Data(contentsOf:path), let value = (try? JSONSerialization.jsonObject(with:data)) as? [String:String], value["desktopInstance"] == launchID else {return}
        startupFailure = value
        try? FileManager.default.removeItem(at:path)
        newerApplication = availableNewerApplication()
    }
    func availableNewerApplication() -> URL? {
        func parts(_ raw:String) -> [Int]? {
            let p = raw.split(separator:".").compactMap{Int($0)}
            return p.count == 3 ? p : nil
        }
        guard let current = parts(Bundle.main.object(forInfoDictionaryKey:"CFBundleShortVersionString") as? String ?? ""),
              let required = parts(startupFailure?["requiredVersion"] ?? "") else {return nil}
        let fm = FileManager.default
        let roots = [URL(fileURLWithPath:"/Applications"),fm.homeDirectoryForCurrentUser.appendingPathComponent("Applications")]
        var candidates:[(URL,[Int])] = []
        for root in roots {
            for url in (try? fm.contentsOfDirectory(at:root,includingPropertiesForKeys:[.isSymbolicLinkKey],options:[.skipsHiddenFiles])) ?? [] where url.pathExtension == "app" {
                guard url.standardizedFileURL != Bundle.main.bundleURL.standardizedFileURL,
                      (try? url.resourceValues(forKeys:[.isSymbolicLinkKey]).isSymbolicLink) != true,
                      let bundle = Bundle(url:url), bundle.bundleIdentifier == Bundle.main.bundleIdentifier,
                      let version = parts(bundle.object(forInfoDictionaryKey:"CFBundleShortVersionString") as? String ?? ""),
                      current.lexicographicallyPrecedes(version), !version.lexicographicallyPrecedes(required) else {continue}
                let check = Process(); check.executableURL = URL(fileURLWithPath:"/usr/bin/codesign");check.arguments = ["--verify","--deep","--strict",url.path]
                check.standardOutput = FileHandle.nullDevice;check.standardError = FileHandle.nullDevice
                do {try check.run();check.waitUntilExit();if check.terminationStatus == 0 {candidates.append((url,version))}} catch {}
            }
        }
        return candidates.sorted{$1.1.lexicographicallyPrecedes($0.1)}.first?.0
    }
    @objc func openNewerApplication() {
        guard let candidate = availableNewerApplication() else {newerApplication = nil;showStatus("未找到可用新版，请重新下载安装包。用户数据已保留。",failure:true);return}
        relaunchApplication(candidate)
    }
    @objc func retryStart() {relaunchApplication(Bundle.main.bundleURL)}
    func relaunchApplication(_ destination: URL) {
        guard !restarting else {return}
        restarting = true
        lifecycleLog("restart requested")
        showStatus("正在关闭本地服务，完成后将自动重新打开…")
        cleanupService { success in
            guard success else {
                self.restarting = false
                self.showStatus("服务未能完全退出，请查看日志后再次重启。",failure:true)
                return
            }
            do {
                guard let executable = Bundle.main.executableURL,
                      let birth = self.processSnapshot()[getpid()]?.1 else {
                    throw NSError(domain:"restart",code:1)
                }
                let helper = Process(); helper.executableURL = executable
                helper.arguments = ["--relaunch",String(getpid()),birth,destination.path,self.logs.appendingPathComponent("lifecycle.log").path]
                helper.standardOutput = FileHandle.nullDevice; helper.standardError = FileHandle.nullDevice
                try helper.run()
                self.lifecycleLog("relaunch helper started; terminating application")
                NSApp.terminate(nil)
            } catch {
                self.restarting = false
                self.lifecycleLog("relaunch helper failed: \(error)")
                self.showStatus("无法自动重新打开应用，请查看日志或退出后手动打开。",failure:true)
            }
        }
    }
    // All callers join the same cleanup. Never discard ownership after the root exits.
    func cleanupService(_ completion: @escaping (Bool) -> Void) {
        cleanupWaiters.append(completion)
        guard !cleaning else {return}
        cleaning = true; stopping = true; ready = false
        returnSoundDelivery?.stop(); returnSoundDelivery = nil
        timer?.invalidate(); processTimer?.invalidate(); web?.stopLoading()
        trackOwned()
        var known = ownedProcesses
        if let proc = server, proc.isRunning, known[proc.processIdentifier] == nil {
            // Unknown identity must prevent successful cleanup, never authorize a signal.
            known[proc.processIdentifier] = "unverified"
        }
        let cleanupProcesses = known
        lifecycleLog("service cleanup started (\(known.count) owned processes)")
        signalOwned(SIGTERM,processes:known)
        let grace = cleanupGrace
        DispatchQueue.global().async {
            func remaining() -> [Int32:String] {
                let snapshot = self.processSnapshot()
                return cleanupProcesses.filter { entry in
                    if let birth = snapshot[entry.key]?.1 {return entry.value == "unverified" || birth == entry.value}
                    return kill(entry.key,0) == 0 || errno == EPERM
                }
            }
            let deadline = Date().addingTimeInterval(grace)
            while !remaining().isEmpty && Date() < deadline {Thread.sleep(forTimeInterval:0.1)}
            let survivors = remaining()
            self.signalOwned(SIGKILL,processes:survivors)
            let forcedDeadline = Date().addingTimeInterval(3)
            while !remaining().isEmpty && Date() < forcedDeadline {Thread.sleep(forTimeInterval:0.1)}
            let success = remaining().isEmpty
            DispatchQueue.main.async {
                self.lifecycleLog("service cleanup \(success ? "complete" : "failed"); forced=\(survivors.count)")
                self.cleaning = false
                if success {self.ownedProcesses = [:]; self.ownedGroup = nil}
                let waiters = self.cleanupWaiters; self.cleanupWaiters = []
                for waiter in waiters {waiter(success)}
            }
        }
    }
    var migrationMessage: String?
    func start() {
        ownedProcesses = [:]
        processTimer?.invalidate()
        ownedGroup = nil
        ready = false; launchID = UUID().uuidString
        startupFailure = nil; newerApplication = nil; migrationMessage = nil
        showStatus("正在准备本地服务，请稍候…")
        let proc = Process(); proc.executableURL = resources.appendingPathComponent("python/bin/python3.12")
        proc.arguments = ["-I", "-B", resources.appendingPathComponent("workbench/server.py").path]
        var env = ProcessInfo.processInfo.environment
        for key in ["PYTHONPATH","PYTHONHOME","DYLD_LIBRARY_PATH","DYLD_INSERT_LIBRARIES"] { env.removeValue(forKey:key) }
        env["FEIYU_DESKTOP"] = "1"; env["FEIYU_INSTANCE"] = launchID; env["FEIYU_PARENT_PID"] = String(getpid())
        env["PATH"] = resources.appendingPathComponent("tools").path + ":" + resources.appendingPathComponent("python/bin").path + ":/usr/bin:/bin:/usr/sbin:/sbin"
        proc.environment = env
        proc.currentDirectoryURL = resources.appendingPathComponent("workbench")
        try? FileManager.default.createDirectory(at:logs,withIntermediateDirectories:true)
        let output = logs.appendingPathComponent("launcher.log")
        if let size = try? output.resourceValues(forKeys:[.fileSizeKey]).fileSize, size > 5*1024*1024 {
            let previous = logs.appendingPathComponent("launcher.previous.log")
            try? FileManager.default.removeItem(at:previous); try? FileManager.default.moveItem(at:output,to:previous)
        }
        if !FileManager.default.fileExists(atPath:output.path) { FileManager.default.createFile(atPath:output.path,contents:nil) }
        let handle = try? FileHandle(forWritingTo:output); handle?.seekToEndOfFile()
        proc.standardOutput = handle; proc.standardError = handle
        let processLaunchID = launchID
        proc.terminationHandler = { [weak self] p in DispatchQueue.main.async {
            guard let self = self, !self.stopping, self.launchID == processLaunchID else { return }
            self.loadStartupFailure()
            let message = self.startupFailure?["message"] ?? (p.terminationStatus == 72
                ? "18427 端口已被其他程序占用。请先退出对应程序，再重启应用。"
                : "本地服务未能运行或已退出，请重启应用；查看日志可了解具体原因。")
            self.cleanupService { success in
                guard !self.restarting else {return}
                self.showStatus(success ? message : "服务未能完全退出，请查看日志后重启应用。",failure:true)
            }
        }}
        do { try proc.run(); server = proc; trackOwned() } catch { showStatus("无法启动内置运行环境，请重新安装飞鱼工作台。",failure:true); return }
        processTimer = Timer.scheduledTimer(withTimeInterval:2,repeats:true) { [weak self] _ in self?.trackOwned() }
        deadline = Date().addingTimeInterval(60)
        timer?.invalidate(); timer = Timer.scheduledTimer(withTimeInterval:0.5,repeats:true) { [weak self] _ in self?.checkHealth() }
    }
    func checkHealth() {
        guard !stopping, server?.isRunning == true else { return }
        if let pid = server?.processIdentifier, getpgid(pid) == pid { ownedGroup = pid }
        let progressPath = logs.appendingPathComponent("startup-progress-\(launchID).json")
        if let data = try? Data(contentsOf:progressPath),
           let value = (try? JSONSerialization.jsonObject(with:data)) as? [String:String],
           value["desktopInstance"] == launchID, let message = value["message"], message != migrationMessage {
            migrationMessage = message
            showStatus(message)
            deadline = Date().addingTimeInterval(600)
        }
        if Date() > deadline {
            cleanupService { success in
                guard !self.restarting else {return}
                self.showStatus(success ? "启动超过预期时间，请查看日志后重启应用。" : "服务未能完全退出，请查看日志后重启应用。",failure:true)
            }
            return
        }

        var req = URLRequest(url:base.appendingPathComponent("api/health")); req.timeoutInterval = 1
        let expected = launchID
        URLSession.shared.dataTask(with:req) { [weak self] data, _, _ in
            guard let data = data, let obj = try? JSONSerialization.jsonObject(with:data) as? [String:Any], obj["desktopInstance"] as? String == expected else { return }
            DispatchQueue.main.async {
                guard let self = self, !self.stopping, self.launchID == expected, self.server?.isRunning == true, !self.ready else {return}
                self.ready = true; self.timer?.invalidate(); self.web.load(URLRequest(url:self.base))
                self.returnSoundDelivery = ReturnSoundDelivery(base: self.base, instance: expected, player: self.returnSoundPlayer)
                self.returnSoundDelivery?.start()
                try? FileManager.default.removeItem(at:progressPath)
            }
        }.resume()
    }
    func webView(_ webView:WKWebView, didFinish navigation:WKNavigation!) {
        syncWindowInsets()
        if ready {statusView?.removeFromSuperview()}
    }
    func syncWindowInsets() {
        guard let url=web.url, local(url) else {return}
        let inset = window.styleMask.contains(.fullScreen) ? 0 : 26
        web.evaluateJavaScript("document.documentElement.style.setProperty('--feiyu-window-inset', '\(inset)px')",completionHandler:nil)
    }
    func windowDidEnterFullScreen(_ notification:Notification) {syncWindowInsets()}
    func windowDidExitFullScreen(_ notification:Notification) {syncWindowInsets()}
    func webView(_ webView:WKWebView, didFailProvisionalNavigation navigation:WKNavigation!, withError error:Error) {
        if !stopping && (error as NSError).code != NSURLErrorCancelled {showStatus("页面未能加载，请重试或查看日志。",failure:true)}
    }
    func local(_ url:URL) -> Bool { url.scheme == "http" && url.host == "127.0.0.1" && url.port == 18427 }
    func webView(_ webView:WKWebView, decidePolicyFor action:WKNavigationAction, decisionHandler:@escaping(WKNavigationActionPolicy)->Void) {
        guard let url = action.request.url else {decisionHandler(.cancel);return}
        if local(url) || url.scheme == "blob" || url.absoluteString == "about:blank" {
            decisionHandler(action.shouldPerformDownload ? .download : .allow)
        } else {
            if ["https","http","codex","workbuddy"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }
            decisionHandler(.cancel)
        }
    }
    func webView(_ webView:WKWebView, createWebViewWith configuration:WKWebViewConfiguration, for action:WKNavigationAction, windowFeatures:WKWindowFeatures)->WKWebView? {
        if let url = action.request.url { if local(url) {webView.load(action.request)} else if ["https","http","codex","workbuddy"].contains(url.scheme ?? "") {NSWorkspace.shared.open(url)} }; return nil
    }
    func webView(_ webView:WKWebView, decidePolicyFor response:WKNavigationResponse, decisionHandler:@escaping(WKNavigationResponsePolicy)->Void) {
        let attachment = (response.response as? HTTPURLResponse)?.value(forHTTPHeaderField:"Content-Disposition")?.lowercased().contains("attachment") == true
        decisionHandler(response.canShowMIMEType && !attachment ? .allow : .download)
    }
    func webView(_ webView:WKWebView, navigationAction:WKNavigationAction, didBecome download:WKDownload) {download.delegate=self}
    func webView(_ webView:WKWebView, navigationResponse:WKNavigationResponse, didBecome download:WKDownload) {download.delegate=self}
    func download(_ download:WKDownload, decideDestinationUsing response:URLResponse, suggestedFilename:String, completionHandler:@escaping(URL?)->Void) {
        let panel = NSSavePanel(); panel.nameFieldStringValue = suggestedFilename
        panel.beginSheetModal(for:window) { completionHandler($0 == .OK ? panel.url : nil) }
    }
    func download(_ download:WKDownload, didFailWithError error:Error, resumeData:Data?) {
        if (error as NSError).code == NSURLErrorCancelled {return}
        let alert=NSAlert(); alert.messageText="文件未能保存，请重新下载。"; alert.beginSheetModal(for:window)
    }
    func webView(_ webView:WKWebView, runOpenPanelWith parameters:WKOpenPanelParameters, initiatedByFrame frame:WKFrameInfo, completionHandler:@escaping([URL]?)->Void) {
        let panel = NSOpenPanel(); panel.allowsMultipleSelection=parameters.allowsMultipleSelection; panel.canChooseDirectories=parameters.allowsDirectories
        panel.beginSheetModal(for:window) { completionHandler($0 == .OK ? panel.urls : nil) }
    }
    func webView(_ webView:WKWebView, runJavaScriptAlertPanelWithMessage message:String, initiatedByFrame frame:WKFrameInfo, completionHandler:@escaping()->Void) {
        let a=NSAlert(); a.messageText=message; a.beginSheetModal(for:window){_ in completionHandler()}
    }
    func webView(_ webView:WKWebView, runJavaScriptConfirmPanelWithMessage message:String, initiatedByFrame frame:WKFrameInfo, completionHandler:@escaping(Bool)->Void) {
        let a=NSAlert(); a.messageText=message; a.addButton(withTitle:"确定"); a.addButton(withTitle:"取消"); a.beginSheetModal(for:window){completionHandler($0 == .alertFirstButtonReturn)}
    }
    func webView(_ webView:WKWebView, runJavaScriptTextInputPanelWithPrompt prompt:String, defaultText:String?, initiatedByFrame frame:WKFrameInfo, completionHandler:@escaping(String?)->Void) {
        let a=NSAlert(); a.messageText=prompt; a.addButton(withTitle:"确定"); a.addButton(withTitle:"取消")
        let field=NSTextField(frame:NSRect(x:0,y:0,width:320,height:24)); field.stringValue=defaultText ?? ""; a.accessoryView=field
        a.beginSheetModal(for:window){completionHandler($0 == .alertFirstButtonReturn ? field.stringValue : nil)}
    }
    func processSnapshot() -> [Int32:(Int32,String)] {
        let task=Process(); task.executableURL=URL(fileURLWithPath:"/bin/ps"); task.arguments=["-axo","pid=,ppid=,lstart="]
        let pipe=Pipe(); task.standardOutput=pipe; task.standardError=FileHandle.nullDevice
        do {try task.run()} catch {return [:]}
        let data=pipe.fileHandleForReading.readDataToEndOfFile(); task.waitUntilExit()
        var result: [Int32:(Int32,String)] = [:]
        for line in (String(data:data,encoding:.utf8) ?? "").split(separator:"\n") {
            let fields=line.split(maxSplits:2,omittingEmptySubsequences:true,whereSeparator:{$0==" " || $0=="\t"})
            if fields.count==3, let pid=Int32(fields[0]), let parent=Int32(fields[1]) {result[pid]=(parent,String(fields[2]))}
        }
        return result
    }
    func trackOwned() {
        guard let root=server?.processIdentifier, server?.isRunning == true else {return}
        let snapshot=processSnapshot()
        var descendants:Set<Int32>=[root]
        var grew=true
        while grew {
            grew=false
            for (pid,info) in snapshot where descendants.contains(info.0) && !descendants.contains(pid) {descendants.insert(pid);grew=true}
        }
        for pid in descendants {if let info=snapshot[pid] {ownedProcesses[pid]=info.1}}
    }
    func signalOwned(_ signal:Int32, processes:[Int32:String]? = nil) {
        let snapshot=processSnapshot()
        for (pid,start) in processes ?? ownedProcesses where snapshot[pid]?.1 == start {kill(pid,signal)}
    }
    func restoreWindow() {
        guard !restarting, let window = window else {return}
        if window.isMiniaturized {window.deminiaturize(nil)}
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
    }
    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows flag:Bool)->Bool {
        restoreWindow(); return true
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool {false}
    func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply {
        lifecycleLog("application quit requested")
        if stopping && !cleaning && ownedProcesses.isEmpty {return .terminateNow}
        cleanupService { success in
            if !success {
                self.restarting = false
                self.showStatus("服务未能完全退出，请查看日志后重试。",failure:true)
            }
            NSApp.reply(toApplicationShouldTerminate:success)
        }
        return .terminateLater
    }
}
// Runs without AppKit startup or the single-instance check. Arguments are passed
// directly to Process, so application paths never become shell commands.
func runRelaunchHelper(_ args: [String]) -> Int32 {
    guard args.count == 6, let parent = Int32(args[2]) else {return 2}
    let owner = Desktop()
    func log(_ message:String) {
        if let handle = try? FileHandle(forWritingTo:URL(fileURLWithPath:args[5])) {
            handle.seekToEndOfFile(); handle.write(Data("\(Date()) relaunch: \(message)\n".utf8)); try? handle.close()
        }
    }
    let end = Date().addingTimeInterval(30)
    while kill(parent,0) == 0 {
        // A reused PID is not the old application. Missing snapshots are retried.
        if let birth = owner.processSnapshot()[parent]?.1, birth != args[3] {break}
        if Date() >= end {log("old application did not exit; cancelled"); return 1}
        Thread.sleep(forTimeInterval:0.1)
    }
    let open = Process(); open.executableURL = URL(fileURLWithPath:"/usr/bin/open")
    open.arguments = ["-n",args[4]]
    do {
        try open.run(); open.waitUntilExit()
        log("open finished with status \(open.terminationStatus)")
        return open.terminationStatus
    } catch {log("open failed: \(error)"); return 1}
}
if CommandLine.arguments.dropFirst().first == "--relaunch" {exit(runRelaunchHelper(CommandLine.arguments))}
let app = WorkbenchApplication.shared
#if NATIVE_SEND
// Use this signed app's identity; do not start Python or a second workbench window.
if CommandLine.arguments.dropFirst().first == "--native-send" {
    app.setActivationPolicy(.accessory)
    do {
        guard let command = NativeSendCommand.parse(Array(CommandLine.arguments.dropFirst(2))) else {
            throw NativeSender.NativeError.invalidRequest
        }
        let sender = try NativeSender(deployment: "desktop")
        switch command {
        case .status: break
        case .authorize: sender.authorize()
        case .reveal: sender.reveal()
        case .probe:
            let id = try sender.probe()
            try sender.write(["requestID": id], name: "last-probe")
        case .submit(let id): try sender.write(sender.submit(requestID: id), name: id)
        }
        try sender.write(sender.status(), name: "status")
        exit(0)
    } catch {
        fputs("Native send failed: \(error)\n", stderr)
        exit(1)
    }
}
#endif
let delegate = Desktop()
app.delegate=delegate; app.setActivationPolicy(.regular); app.run()
