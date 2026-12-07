import AppKit
import Darwin

let target=URL(fileURLWithPath:"/Applications/飞鱼工作台.app")
let resources=Bundle.main.resourceURL!
let payload=resources.appendingPathComponent("Payload/飞鱼工作台.app")
func command(_ executable:String,_ arguments:[String]) throws -> String {
    let p=Process();p.executableURL=URL(fileURLWithPath:executable);p.arguments=arguments
    let pipe=Pipe();p.standardOutput=pipe;p.standardError=pipe
    try p.run();let data=pipe.fileHandleForReading.readDataToEndOfFile();p.waitUntilExit()
    let output=String(data:data,encoding:.utf8) ?? ""
    guard p.terminationStatus==0 else {throw InstallFailure(output.isEmpty ? "系统操作失败（\(p.terminationStatus)）" : output)}
    return output
}
func verifyApplication(_ url:URL) throws {
    _ = try AppInstallRecord(url)
    _ = try command("/usr/bin/codesign",["--verify","--deep","--strict",url.path])
}
func shellQuote(_ value:String)->String {"'"+value.replacingOccurrences(of:"'",with:"'\\''")+"'"}
let transactionRoot=URL(fileURLWithPath:"/Library/Application Support/FeiyuWorkbenchInstaller")
func appFingerprint(_ url:URL) throws -> String {
    let output=try command("/usr/bin/codesign",["-d","--verbose=4",url.path])
    guard let line=output.split(separator:"\n").first(where:{$0.hasPrefix("CDHash=")}) else {throw InstallFailure("无法读取应用签名摘要。")}
    return String(line)
}
func commitForUser(_ uid:uid_t) throws {
    // This entry is also safe if invoked separately: no GUI-only safety gates.
    guard geteuid()==0,uid>0,let pw=getpwuid(uid) else {throw InstallFailure("安装系统目录需要系统授权。")}
    var console=stat();guard stat("/dev/console",&console)==0,console.st_uid==uid else {throw InstallFailure("只能为当前登录用户执行安装。")}
    let home=URL(fileURLWithPath:String(cString:pw.pointee.pw_dir))
    let dataRoot=home.appendingPathComponent("Library/Application Support/FeiyuWorkbench")
    let lockURL=dataRoot.appendingPathComponent("desktop.lock")
    var dataLock:Int32 = -1
    if FileManager.default.fileExists(atPath:lockURL.path) {
        dataLock=open(lockURL.path,O_RDWR|O_NOFOLLOW)
        guard dataLock>=0,flock(dataLock,LOCK_EX|LOCK_NB)==0 else {if dataLock>=0 {Darwin.close(dataLock)};throw InstallFailure("本地服务仍在运行，安装已停止。")}
    }
    defer {if dataLock>=0 {flock(dataLock,LOCK_UN);Darwin.close(dataLock)}}
    func safetyChecks() throws {
        let rows=try command("/bin/ps",["-axo","uid=,comm="])
        for row in rows.split(separator:"\n") {
            let parts=row.trimmingCharacters(in:.whitespaces).split(separator:" ",maxSplits:1,omittingEmptySubsequences:true)
            guard parts.count==2 else {continue}
            let executable=String(parts[1]).trimmingCharacters(in:.whitespaces)
            if executable.hasSuffix("/Contents/MacOS/FeiyuWorkbench") {
                throw InstallFailure("检测到工作台仍在运行，请退出后再安装（不结束其他用户的进程）。")
            }
        }
        let roots=[target.deletingLastPathComponent(),home.appendingPathComponent("Applications")]
        try InstallerCore.validate(source:payload,existing:InstallerCore.scan(roots),requiredVersion:InstallerCore.requiredVersion(dataRoot))
    }
    try InstallTransaction.replace(source:payload,target:target,verify:verifyApplication,workingDirectory:transactionRoot,
        fingerprint:appFingerprint,beforeCopy:safetyChecks,beforeActivate:safetyChecks)
}
if CommandLine.arguments.count>=2 && CommandLine.arguments[1]=="--commit" {
    do {
        guard CommandLine.arguments.count==3,let uid=UInt32(CommandLine.arguments[2]) else {throw InstallFailure("安装调用参数无效。")}
        try commitForUser(uid);exit(0)
    } catch {fputs("\(error.localizedDescription)\n",stderr);exit(1)}
}
if CommandLine.arguments.contains("--verify-payload") {
    do {try verifyApplication(payload);print("PASS: installer payload signature and identity");exit(0)}
    catch {fputs("\(error.localizedDescription)\n",stderr);exit(1)}
}
// Keep AppKit keyboard/action semantics while matching the approved design.
final class InstallerButton:NSButton {
    var primary=false
    var isBusy=false {didSet {if isBusy != oldValue {updateBusyAnimation()};needsDisplay=true}}
    private var busyTimer:Timer?
    private var visibleDots=3
    private func updateBusyAnimation() {
        busyTimer?.invalidate();busyTimer=nil;visibleDots=3
        guard isBusy,window != nil,!NSWorkspace.shared.accessibilityDisplayShouldReduceMotion else {return}
        visibleDots=1
        let timer=Timer(timeInterval:0.35,repeats:true){[weak self] timer in
            guard let self=self,self.isBusy else {timer.invalidate();return}
            self.visibleDots=self.visibleDots%3+1;self.needsDisplay=true
        }
        busyTimer=timer
        // Continue during AppKit event tracking, without changing the button title
        // or its measured width on each frame.
        RunLoop.main.add(timer,forMode:.common)
    }
    override func viewDidMoveToWindow() {super.viewDidMoveToWindow();updateBusyAnimation()}
    deinit {busyTimer?.invalidate()}
    var titleColor:NSColor {primary && (isEnabled || isBusy) ? .white : (isEnabled ? .labelColor : .secondaryLabelColor)}
    override var intrinsicContentSize:NSSize {NSSize(width:title.size(withAttributes:[.font:NSFont.systemFont(ofSize:15)]).width+36,height:42)}
    override func draw(_ dirtyRect:NSRect) {
        let rect=bounds.insetBy(dx:0.5,dy:0.5)
        let path=NSBezierPath(roundedRect:rect,xRadius:9,yRadius:9)
        (primary ? NSColor(calibratedWhite:isHighlighted ? 0.24 : 0.125,alpha:1) : NSColor.white).setFill();path.fill()
        (primary ? NSColor(calibratedWhite:0.125,alpha:1) : NSColor(calibratedWhite:0.84,alpha:1)).setStroke();path.lineWidth=1;path.stroke()
        let attrs:[NSAttributedString.Key:Any]=[.font:NSFont.systemFont(ofSize:15),.foregroundColor:titleColor]
        let size=title.size(withAttributes:attrs)
        let origin=NSPoint(x:(bounds.width-size.width)/2,y:(bounds.height-size.height)/2)
        if isBusy && title.hasSuffix("…") {
            let text=String(title.dropLast()),textWidth=text.size(withAttributes:attrs).width
            text.draw(at:origin,withAttributes:attrs)
            let dotWidth=".".size(withAttributes:attrs).width,slot=(size.width-textWidth)/3
            for index in 0..<3 {
                var dotAttrs=attrs
                dotAttrs[.foregroundColor]=titleColor.withAlphaComponent(index<visibleDots ? 1 : 0.18)
                ".".draw(at:NSPoint(x:origin.x+textWidth+CGFloat(index)*slot+(slot-dotWidth)/2,y:origin.y),withAttributes:dotAttrs)
            }
        } else {title.draw(at:origin,withAttributes:attrs)}
    }
}
final class Installer:NSObject,NSApplicationDelegate,NSWindowDelegate {
    var window:NSWindow!
    var headline=NSTextField(labelWithString:"")
    var message=NSTextField(wrappingLabelWithString:"")
    var details=NSTextView()
    var install=InstallerButton(title:"安装并保留数据",target:nil,action:nil)
    var cancel=InstallerButton(title:"取消",target:nil,action:nil)
    var versionValue=NSTextField(labelWithString:"")
    var metadata=NSStackView()
    var foot=NSTextField(wrappingLabelWithString:"安装前会请你退出工作台；需要权限时由系统请求授权。")
    var working=false,completed=false
    var existing:[AppInstallRecord]=[]
    let home=FileManager.default.homeDirectoryForCurrentUser
    var dataRoot:URL {home.appendingPathComponent("Library/Application Support/FeiyuWorkbench")}
    var roots:[URL] {[target.deletingLastPathComponent(),home.appendingPathComponent("Applications")]}
    func applicationDidFinishLaunching(_ notification:Notification) {
        NSApp.setActivationPolicy(.regular)
        let menu=NSMenu(),item=NSMenuItem(),appMenu=NSMenu();menu.addItem(item);item.submenu=appMenu
        appMenu.addItem(withTitle:"退出安装程序",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q");NSApp.mainMenu=menu
        window=NSWindow(contentRect:NSRect(x:0,y:0,width:724,height:640),styleMask:[.titled,.closable,.miniaturizable],backing:.buffered,defer:false)
        window.title="安装飞鱼工作台";window.delegate=self;window.isReleasedWhenClosed=false
        window.titlebarAppearsTransparent=true;window.titleVisibility = .hidden
        window.appearance=NSAppearance(named:.aqua)
        window.backgroundColor=NSColor(calibratedWhite:0.94,alpha:1)
        let panel=NSView();panel.wantsLayer=true;panel.layer?.backgroundColor=NSColor(calibratedWhite:0.98,alpha:1).cgColor
        panel.layer?.cornerRadius=16;panel.layer?.borderWidth=1;panel.layer?.borderColor=NSColor(calibratedWhite:0.87,alpha:1).cgColor
        panel.translatesAutoresizingMaskIntoConstraints=false;window.contentView!.addSubview(panel)
        NSLayoutConstraint.activate([panel.leadingAnchor.constraint(equalTo:window.contentView!.leadingAnchor,constant:22),panel.trailingAnchor.constraint(equalTo:window.contentView!.trailingAnchor,constant:-22),panel.topAnchor.constraint(equalTo:window.contentView!.topAnchor,constant:18),panel.bottomAnchor.constraint(equalTo:window.contentView!.bottomAnchor,constant:-22)])
        let logo=NSImageView();logo.image=NSImage(contentsOf:resources.appendingPathComponent("Feiyu.icns"));logo.widthAnchor.constraint(equalToConstant:64).isActive=true;logo.heightAnchor.constraint(equalToConstant:64).isActive=true
        headline.font = .systemFont(ofSize:26,weight:.semibold);headline.alignment = .center
        message.font = .systemFont(ofSize:15);message.alignment = .center;message.textColor = .secondaryLabelColor;message.preferredMaxLayoutWidth=568
        func row(_ title:String,_ value:NSTextField)->NSStackView {
            let label=NSTextField(labelWithString:title);label.font = .systemFont(ofSize:15,weight:.semibold)
            value.font = .systemFont(ofSize:15);value.alignment = .right;value.isSelectable=true;value.lineBreakMode = .byTruncatingMiddle
            let spacer=NSView();let row=NSStackView(views:[label,spacer,value]);row.spacing=20;row.distribution = .fill
            label.setContentHuggingPriority(.required,for:.horizontal);value.setContentHuggingPriority(.defaultHigh,for:.horizontal)
            return row
        }
        metadata=NSStackView(views:[row("即将安装",versionValue),row("安装位置",NSTextField(labelWithString:target.path))]);metadata.orientation = .vertical;metadata.alignment = .leading;metadata.spacing=8
        for row in metadata.arrangedSubviews {row.widthAnchor.constraint(equalTo:metadata.widthAnchor).isActive=true}
        let separator=NSBox();separator.boxType = .separator
        details.font = .systemFont(ofSize:13);details.textColor = .labelColor;details.isSelectable=true;details.isEditable=false
        details.textContainerInset=NSSize(width:0,height:0);details.textContainer?.lineFragmentPadding=0
        details.isVerticallyResizable=true;details.isHorizontallyResizable=false
        details.autoresizingMask=[.width];details.textContainer?.widthTracksTextView=true;details.drawsBackground=false
        let paragraph=NSMutableParagraphStyle();paragraph.lineSpacing=7
        details.defaultParagraphStyle=paragraph
        let detailScroll=NSScrollView();detailScroll.documentView=details;detailScroll.hasVerticalScroller=true;detailScroll.drawsBackground=false;detailScroll.borderType = .noBorder
        detailScroll.heightAnchor.constraint(equalToConstant:94).isActive=true
        let card=NSStackView(views:[metadata,separator,detailScroll]);card.orientation = .vertical;card.alignment = .leading;card.spacing=14;card.edgeInsets=NSEdgeInsets(top:20,left:20,bottom:20,right:20)
        card.wantsLayer=true;card.layer?.backgroundColor=NSColor.white.cgColor;card.layer?.cornerRadius=12;card.layer?.borderWidth=1;card.layer?.borderColor=NSColor(calibratedWhite:0.89,alpha:1).cgColor
        card.widthAnchor.constraint(equalToConstant:568).isActive=true
        for item in [metadata,separator,detailScroll] {item.widthAnchor.constraint(equalToConstant:528).isActive=true}
        install.target=self;install.action=#selector(begin);install.isBordered=false;install.primary=true;install.keyEquivalent="\r"
        cancel.target=self;cancel.action=#selector(close);cancel.isBordered=false
        install.widthAnchor.constraint(greaterThanOrEqualToConstant:install.intrinsicContentSize.width).isActive=true
        foot.font = .systemFont(ofSize:12);foot.textColor = .secondaryLabelColor;foot.alignment = .center;foot.preferredMaxLayoutWidth=568
        let buttons=NSStackView(views:[cancel,install]);buttons.spacing=12
        let stack=NSStackView(views:[logo,headline,message,card,buttons,foot]);stack.orientation = .vertical;stack.spacing=24;stack.setCustomSpacing(16,after:headline);stack.setCustomSpacing(20,after:buttons);stack.translatesAutoresizingMaskIntoConstraints=false
        panel.addSubview(stack)
        NSLayoutConstraint.activate([stack.centerXAnchor.constraint(equalTo:panel.centerXAnchor),stack.centerYAnchor.constraint(equalTo:panel.centerYAnchor),stack.widthAnchor.constraint(equalToConstant:568)])
        do {try preflight();headline.stringValue="安装飞鱼工作台";message.stringValue="安装新版本，保留你的工作成果。"}
        catch {showError(error)}
        window.center();window.makeKeyAndOrderFront(nil);NSApp.activate(ignoringOtherApps:true)
    }
    func preflight() throws {
        do {
            existing=try InstallerCore.scan(roots)
            if FileManager.default.fileExists(atPath:target.path) {_ = try AppInstallRecord(target)}
        } catch {
            // The root helper verifies and recovers an interrupted transaction
            // before rescanning. Never try to repair protected files in the GUI.
            guard FileManager.default.fileExists(atPath:transactionRoot.path) else {throw error}
            existing=[]
        }
        try InstallerCore.validate(source:payload,existing:existing,requiredVersion:InstallerCore.requiredVersion(dataRoot))
        let version=try AppInstallRecord(payload).version.text
        #if arch(arm64)
        let architecture="Apple 芯片版"
        #else
        let architecture="Intel 版"
        #endif
        versionValue.stringValue="\(version) · \(architecture)"
        details.string=(existing.isEmpty ? "首次安装" : "发现已安装版本 "+Array(Set(existing.map{$0.version.text})).sorted().joined(separator:"、"))+"\n新版会替换系统目录中的应用，其他旧副本移入废纸篓。\n程序坞入口将指向新版；账号、素材和插件数据保留。"

    }
    func running()->[NSRunningApplication] {NSRunningApplication.runningApplications(withBundleIdentifier:AppInstallRecord.identifier)}
    @objc func begin() {
        if completed {NSWorkspace.shared.openApplication(at:target,configuration:NSWorkspace.OpenConfiguration()){_,error in DispatchQueue.main.async {if let error=error {self.showError(error)}else {NSApp.terminate(nil)}}};return}
        guard !working else{return}
        do {try preflight()}catch {showError(error);return}
        let apps=running()
        if !apps.isEmpty {
            let alert=NSAlert();alert.messageText="退出工作台后继续安装？";alert.informativeText="工作台将正常清理本地任务后退出。已提交的云端任务可能继续执行，更新后可按原规则恢复。";alert.addButton(withTitle:"退出并继续");alert.addButton(withTitle:"取消")
            guard alert.runModal() == .alertFirstButtonReturn else{return}
        }
        setInstalling(true);message.stringValue="正在退出工作台…"
        for app in apps {if !app.terminate(){fail(InstallFailure("无法请求工作台退出，请先手动退出再安装。"));return}}
        let deadline=Date().addingTimeInterval(20)
        Timer.scheduledTimer(withTimeInterval:0.25,repeats:true){timer in
            if self.running().isEmpty {timer.invalidate();self.performInstall()}
            else if Date()>deadline {timer.invalidate();self.fail(InstallFailure("工作台尚未退出，安装已停止。没有替换应用或清理数据。"))}
        }
    }
    func performInstall() {
        do {try preflight()} catch {fail(error);return}
        message.stringValue="正在校验应用；系统将请求安装授权…"
        let uid=getuid()
        DispatchQueue.global(qos:.userInitiated).async {
            do {
                try verifyApplication(payload)
                let shell=shellQuote(Bundle.main.executableURL!.path)+" --commit \(uid)"
                let literal="\""+shell.replacingOccurrences(of:"\\",with:"\\\\").replacingOccurrences(of:"\"",with:"\\\"")+"\""
                _ = try command("/usr/bin/osascript",["-e","do shell script \(literal) with administrator privileges"])
                try verifyApplication(target)
                DispatchQueue.main.async {self.finishInstall()}
            }catch {DispatchQueue.main.async {self.fail(error)}}
        }
    }
    func finishInstall() {
        var warnings:[String]=[]
        for old in existing where old.url.standardizedFileURL != target.standardizedFileURL {
            do {
                let current=try AppInstallRecord(old.url),installed=try AppInstallRecord(target)
                let attributes=try FileManager.default.attributesOfItem(atPath:old.url.path)
                guard (attributes[.ownerAccountID] as? NSNumber)?.uint32Value==getuid() else {throw InstallFailure("此副本不属于当前用户，已保留。")}
                guard current.version<=installed.version else {throw InstallFailure("发现更高版本，已保留：\(old.url.path)")}
                var trash:NSURL?;try FileManager.default.trashItem(at:old.url,resultingItemURL:&trash)
            }catch {warnings.append("旧副本未清理：\(old.url.path)；\(error.localizedDescription)")}
        }
        do {try fixDock()}catch {warnings.append("程序坞未更新：\(error.localizedDescription)")}
        setInstalling(false);completed=true
        headline.stringValue=warnings.isEmpty ? "安装完成" : "应用已安装，部分整理未完成"
        message.stringValue="新版已安装到系统“应用程序”目录，用户数据保留。"
        details.string=warnings.isEmpty ? "✓ 旧副本已整理\n✓ 程序坞已指向新版\n✓ 账号、素材和插件数据保留" : warnings.joined(separator:"\n")
        foot.stringValue="可以关闭此窗口并推出安装磁盘。"
        install.title="打开飞鱼工作台";install.invalidateIntrinsicContentSize();install.isEnabled=true;cancel.title="关闭";cancel.isEnabled=true
    }
    func fixDock() throws {
        let domain="com.apple.dock" as CFString,key="persistent-apps" as CFString
        CFPreferencesAppSynchronize(domain)
        let old=CFPreferencesCopyAppValue(key,domain) as? [[String:Any]] ?? []
        let entries=DockEntries.replacing(old,knownPaths:existing.map{$0.url.path},target:target)
        CFPreferencesSetAppValue(key,entries as CFArray,domain)
        guard CFPreferencesAppSynchronize(domain) else {throw InstallFailure("无法保存程序坞设置，请手动固定系统目录中的新版。")}
        let saved=CFPreferencesCopyAppValue(key,domain) as? [[String:Any]] ?? []
        guard NSArray(array:saved).isEqual(to:entries) else {throw InstallFailure("程序坞设置校验失败。")}
        for dock in NSRunningApplication.runningApplications(withBundleIdentifier:"com.apple.dock") {kill(dock.processIdentifier,SIGTERM)}
    }
    func showError(_ error:Error){headline.stringValue="暂时无法安装";message.stringValue=error.localizedDescription.contains("-128") ? "已取消系统授权，未替换应用；用户数据保留。" : error.localizedDescription;install.isEnabled=false;details.string="当前应用及用户数据不会被清理。请处理上述原因后重新打开安装程序。"}
    func setInstalling(_ value:Bool) {
        working=value;install.isBusy=value;install.isEnabled = !value;cancel.isEnabled = !value
        install.title=value ? "正在安装中…" : "安装并保留数据"
        install.invalidateIntrinsicContentSize();install.needsDisplay=true
    }
    func fail(_ error:Error){setInstalling(false);showError(error);cancel.isEnabled=true}
    @objc func close(){if !working {NSApp.terminate(nil)}}
    func windowShouldClose(_ sender:NSWindow)->Bool {!working}
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool {true}
    func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply {working ? .terminateCancel : .terminateNow}
}
let app=NSApplication.shared
let delegate=Installer();app.delegate=delegate;app.run()
