import Foundation
import Darwin

struct InstallFailure: LocalizedError {
    let message:String
    init(_ message:String) {self.message=message}
    var errorDescription:String? {message}
}
struct AppVersion: Comparable {
    let parts:[Int]
    let text:String
    init(_ text:String) throws {
        let raw=text.split(separator:".",omittingEmptySubsequences:false)
        guard raw.count==3,raw.allSatisfy({!$0.isEmpty && $0.allSatisfy(\.isNumber)}),raw.allSatisfy({Int($0) != nil}) else {throw InstallFailure("无法识别版本号：\(text)")}
        parts=raw.map{Int($0)!};self.text=text
    }
    static func < (l:Self,r:Self)->Bool {l.parts.lexicographicallyPrecedes(r.parts)}
    static func == (l:Self,r:Self)->Bool {l.parts==r.parts}
}
struct AppInstallRecord {
    static let identifier="cc.qqtoken.feiyu.workbench"
    let url:URL
    let version:AppVersion
    init(_ url:URL) throws {
        let value=try url.resourceValues(forKeys:[.isSymbolicLinkKey,.isDirectoryKey])
        guard value.isSymbolicLink != true,value.isDirectory==true,url.pathExtension=="app" else {throw InstallFailure("应用路径不是独立的应用目录：\(url.path)")}
        guard let info=Self.info(url),info["CFBundleIdentifier"] as? String==Self.identifier,
              let version=info["CFBundleShortVersionString"] as? String else {throw InstallFailure("应用标识或版本无效：\(url.path)")}
        self.url=url;self.version=try AppVersion(version)
        let release=url.appendingPathComponent("Contents/Resources/workbench/desktop-release.json")
        if FileManager.default.fileExists(atPath:release.path) {
            let data=try JSONSerialization.jsonObject(with:Data(contentsOf:release)) as? [String:Any]
            guard data?["version"] as? String==version else {throw InstallFailure("应用版本清单不一致：\(url.path)")}
        }
    }
    static func info(_ url:URL)->[String:Any]? {
        guard let data=try? Data(contentsOf:url.appendingPathComponent("Contents/Info.plist")) else {return nil}
        return (try? PropertyListSerialization.propertyList(from:data,format:nil)) as? [String:Any]
    }
}
enum InstallerCore {
    static func scan(_ roots:[URL]) throws -> [AppInstallRecord] {
        var result:[AppInstallRecord]=[]
        for root in roots where FileManager.default.fileExists(atPath:root.path) {
            for url in try FileManager.default.contentsOfDirectory(at:root,includingPropertiesForKeys:nil,options:[.skipsHiddenFiles]) where url.pathExtension=="app" {
                if AppInstallRecord.info(url)?["CFBundleIdentifier"] as? String==AppInstallRecord.identifier {result.append(try AppInstallRecord(url))}
            }
        }
        return result
    }
    static func validate(source:URL,existing:[AppInstallRecord],requiredVersion:String?) throws {
        let next=try AppInstallRecord(source)
        if let requiredVersion=requiredVersion,try next.version < AppVersion(requiredVersion) {throw InstallFailure("用户数据需要 \(requiredVersion) 或更新版本，不能安装 \(next.version.text)。")}
        if let newer=existing.first(where:{$0.version>next.version}) {throw InstallFailure("已安装更高版本 \(newer.version.text)：\(newer.url.path)。已停止降级安装。")}
    }
    static func requiredVersion(_ dataRoot:URL) throws -> String? {
        var versions:[AppVersion]=[]
        for name in ["desktop-data-version.json","desktop-data-version.previous.json"] {
            let url=dataRoot.appendingPathComponent(name)
            if FileManager.default.fileExists(atPath:url.path) {
                guard let object=try JSONSerialization.jsonObject(with:Data(contentsOf:url)) as? [String:Any],let v=object["version"] as? String else {throw InstallFailure("数据版本记录损坏，请保留数据并联系支持。")}
                versions.append(try AppVersion(v))
            }
        }
        return versions.max()?.text
    }
}
enum InstallTransaction {
    // The real helper supplies only the fixed /Applications target; tests use private roots.
    static func replace(source:URL,target:URL,verify:(URL)throws->Void,workingDirectory:URL? = nil,
                        fingerprint:((URL)throws->String)? = nil,beforeCopy:()throws->Void = {},beforeActivate:()throws->Void = {}) throws {
        let fm=FileManager.default
        let parent=target.deletingLastPathComponent()
        let work=workingDirectory ?? parent.appendingPathComponent(".FeiyuWorkbench-install")
        if fm.fileExists(atPath:work.path) {
            let attributes=try fm.attributesOfItem(atPath:work.path)
            guard try work.resourceValues(forKeys:[.isSymbolicLinkKey]).isSymbolicLink != true,
                  (attributes[.ownerAccountID] as? NSNumber)?.uint32Value == geteuid(),
                  ((attributes[.posixPermissions] as? NSNumber)?.intValue ?? 0) & 0o077 == 0 else {throw InstallFailure("安装暂存目录权限异常，已停止。")}
        } else {try fm.createDirectory(at:work,withIntermediateDirectories:false,attributes:[.posixPermissions:0o700])}
        let fd=open(work.appendingPathComponent("install.lock").path,O_CREAT|O_RDWR|O_NOFOLLOW,0o600)
        guard fd>=0 else {throw InstallFailure("无法取得安装锁。")}
        defer {close(fd)}
        guard flock(fd,LOCK_EX|LOCK_NB)==0 else {throw InstallFailure("另一个安装程序正在运行，请稍后重试。")}
        defer {flock(fd,LOCK_UN)}
        let stage=work.appendingPathComponent("Next.app"),backup=work.appendingPathComponent("Previous.app")
        // Recover an interrupted rename before examining the new request.
        if fm.fileExists(atPath:backup.path) {
            try verify(backup)
            if !fm.fileExists(atPath:target.path) {try fm.moveItem(at:backup,to:target)}
            else {
                var valid=false
                do {try verify(target);valid=true} catch {}
                if valid {try fm.removeItem(at:backup)}
                else {
                    // Preserve the damaged candidate for diagnosis; restore the signed old app.
                    try fm.moveItem(at:target,to:work.appendingPathComponent("Rejected-"+UUID().uuidString+".app"))
                    try fm.moveItem(at:backup,to:target)
                }
            }
        }
        try beforeCopy()
        let incoming=try AppInstallRecord(source)
        if fm.fileExists(atPath:target.path) {
            let old=try AppInstallRecord(target)
            guard old.version<=incoming.version else {throw InstallFailure("目标目录已存在更高版本，停止安装。")}
        }
        try verify(source)
        let seal = try fingerprint?(source)
        if fm.fileExists(atPath:stage.path) {try fm.removeItem(at:stage)}
        try fm.copyItem(at:source,to:stage)
        do {
            try verify(stage)
            if let seal=seal,try fingerprint?(stage) != seal {throw InstallFailure("暂存应用与来源不一致。") }
            if fm.fileExists(atPath:target.path) {try fm.moveItem(at:target,to:backup)}
            do {
                try beforeActivate()
                try fm.moveItem(at:stage,to:target)
                try verify(target)
                if let seal=seal,try fingerprint?(target) != seal {throw InstallFailure("安装结果与来源不一致。") }
            } catch {
                if fm.fileExists(atPath:target.path) {try fm.removeItem(at:target)}
                if fm.fileExists(atPath:backup.path) {try fm.moveItem(at:backup,to:target)}
                throw error
            }
        } catch {
            if fm.fileExists(atPath:stage.path) {try? fm.removeItem(at:stage)}
            throw error
        }
        // The new app is verified. Failure to clear backup must not roll it back.
        if fm.fileExists(atPath:backup.path) {try? fm.removeItem(at:backup)}
        // Keep the locked directory so concurrent callers cannot lock a new inode.
    }
}
enum DockEntries {
    static func replacing(_ entries:[[String:Any]],knownPaths:[String],target:URL)->[[String:Any]] {
        var found=false,result:[[String:Any]]=[]
        let tile:[String:Any] = ["tile-type":"file-tile","tile-data":["file-data":["_CFURLString":target.absoluteString,"_CFURLStringType":15],"file-label":"飞鱼工作台","file-type":41,"bundle-identifier":AppInstallRecord.identifier]]
        for item in entries {
            let data=item["tile-data"] as? [String:Any] ?? [:]
            let file=data["file-data"] as? [String:Any] ?? [:]
            let path=(file["_CFURLString"] as? String).flatMap{URL(string:$0)?.path} ?? ""
            if data["bundle-identifier"] as? String==AppInstallRecord.identifier || knownPaths.contains(path) || path==target.path {
                if !found {result.append(tile);found=true}
            } else {result.append(item)}
        }
        if !found {result.append(tile)}
        return result
    }
}
