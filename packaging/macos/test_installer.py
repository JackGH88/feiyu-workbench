"""Installer transaction tests; all applications, Dock entries and data are temporary."""
from pathlib import Path
import subprocess,tempfile
HERE=Path(__file__).resolve().parent
TEST=r'''
import Foundation
func expectFailure(_ block:() throws -> Void) {do {try block();fatalError("expected rejection")} catch {}}
let root=URL(fileURLWithPath:CommandLine.arguments[1]);let fm=FileManager.default
func app(_ name:String,_ version:String,id:String=AppInstallRecord.identifier) throws -> URL {
 let p=root.appendingPathComponent(name);try fm.createDirectory(at:p.appendingPathComponent("Contents"),withIntermediateDirectories:true)
 let d:[String:Any] = ["CFBundleIdentifier":id,"CFBundleShortVersionString":version]
 try PropertyListSerialization.data(fromPropertyList:d,format:.xml,options:0).write(to:p.appendingPathComponent("Contents/Info.plist"));return p
}
let source=try app("来源 中文.app","0.1.13"), destination=try app("Applications/飞鱼工作台.app","0.1.12")
let other=try app("用户 Applications/飞鱼工作台.app","0.1.10")
_ = try app("Applications/同名.app","0.1.12",id:"unrelated")
let roots=[destination.deletingLastPathComponent(),other.deletingLastPathComponent()]
let records=try InstallerCore.scan(roots)
assert(records.count==2)
try InstallerCore.validate(source:source,existing:records,requiredVersion:"0.1.12")
expectFailure {try InstallerCore.validate(source:source,existing:records,requiredVersion:"0.1.14")}
let future=try app("future.app","0.2.0")
expectFailure {try InstallerCore.validate(source:source,existing:[try AppInstallRecord(future)],requiredVersion:nil)}
let userData=root.appendingPathComponent("Library/Application Support/FeiyuWorkbench/account.txt")
try fm.createDirectory(at:userData.deletingLastPathComponent(),withIntermediateDirectories:true);try Data("keep".utf8).write(to:userData)
let verify:(URL)throws->Void={_ = try AppInstallRecord($0)}
try InstallTransaction.replace(source:source,target:destination,verify:verify)
assert((try! AppInstallRecord(destination)).version == (try! AppVersion("0.1.13")))
try InstallTransaction.replace(source:source,target:destination,verify:verify)
assert((try! String(contentsOf:userData))=="keep")
let first=root.appendingPathComponent("first/飞鱼工作台.app")
try fm.createDirectory(at:first.deletingLastPathComponent(),withIntermediateDirectories:true)
try InstallTransaction.replace(source:source,target:first,verify:verify)
assert(fm.fileExists(atPath:first.path))
let upgrade=try app("new.app","0.1.14")
expectFailure {try InstallTransaction.replace(source:upgrade,target:destination,verify:verify,beforeActivate:{throw InstallFailure("injected swap failure")})}
assert((try! AppInstallRecord(destination)).version == (try! AppVersion("0.1.13")))
expectFailure {try InstallTransaction.replace(source:upgrade,target:destination,verify:{_ in throw InstallFailure("invalid signature")})}
assert((try! AppInstallRecord(destination)).version == (try! AppVersion("0.1.13")))

// Recover an interrupted replacement with only the prior bundle remaining.
let recovery=root.appendingPathComponent("recovery/飞鱼工作台.app")
let journal=recovery.deletingLastPathComponent().appendingPathComponent(".FeiyuWorkbench-install")
try fm.createDirectory(at:journal,withIntermediateDirectories:true,attributes:[.posixPermissions:0o700])
try fm.copyItem(at:source,to:journal.appendingPathComponent("Previous.app"))
expectFailure {try InstallTransaction.replace(source:upgrade,target:recovery,verify:{u in if u.lastPathComponent == "Next.app" {throw InstallFailure("copy damaged")};try verify(u)})}
assert((try! AppInstallRecord(recovery)).version == (try! AppVersion("0.1.13")))
// Failure after activation restores the old version as well.
var verifies=0
expectFailure {try InstallTransaction.replace(source:upgrade,target:destination,verify:{u in verifies += 1;if u==destination {throw InstallFailure("post activation failure")};try verify(u)})}
assert((try! AppInstallRecord(destination)).version == (try! AppVersion("0.1.13")))

// Invalid activated target must recover the valid previous application.
let broken=root.appendingPathComponent("broken/飞鱼工作台.app")
let brokenWork=broken.deletingLastPathComponent().appendingPathComponent(".FeiyuWorkbench-install")
try fm.createDirectory(at:brokenWork,withIntermediateDirectories:true,attributes:[.posixPermissions:0o700])
try fm.copyItem(at:source,to:brokenWork.appendingPathComponent("Previous.app"))
try fm.createDirectory(at:broken,withIntermediateDirectories:true)
expectFailure {try InstallTransaction.replace(source:upgrade,target:broken,verify:{u in if u.lastPathComponent == "Next.app" {throw InstallFailure("stage invalid")};try verify(u)})}
assert((try! AppInstallRecord(broken)).version == (try! AppVersion("0.1.13")))

// Refuse group/other writable transaction directories before touching apps.
let unsafe=root.appendingPathComponent("unsafe-state")
try fm.createDirectory(at:unsafe,withIntermediateDirectories:true)
try fm.setAttributes([.posixPermissions:0o777],ofItemAtPath:unsafe.path)
expectFailure {try InstallTransaction.replace(source:upgrade,target:destination,verify:verify,workingDirectory:unsafe)}
assert((try! AppInstallRecord(destination)).version == (try! AppVersion("0.1.13")))
// Entry-point guards and signature identity run inside the transaction.
expectFailure {try InstallTransaction.replace(source:upgrade,target:destination,verify:verify,beforeCopy:{throw InstallFailure("service still running")})}
expectFailure {try InstallTransaction.replace(source:upgrade,target:destination,verify:verify,fingerprint:{$0==upgrade ? "expected" : "different"})}
assert((try! AppInstallRecord(destination)).version == (try! AppVersion("0.1.13")))
let unrelated=try app("unrelated.app","0.1.0",id:"other")
expectFailure {try InstallTransaction.replace(source:source,target:unrelated,verify:verify)}
let link=root.appendingPathComponent("symlink.app");try fm.createSymbolicLink(at:link,withDestinationURL:destination)
expectFailure {_ = try AppInstallRecord(link)}
let oldTile:[String:Any] = ["tile-data":["file-data":["_CFURLString":other.absoluteString],"bookmark":"stale"]]
let neighbor:[String:Any] = ["tile-data":["file-label":"Other app"]]
let updated=DockEntries.replacing([neighbor,oldTile,oldTile],knownPaths:[other.path],target:destination)
assert(updated.count==2 && NSDictionary(dictionary:updated[0]).isEqual(to:neighbor))
let data=updated[1]["tile-data"] as! [String:Any]
assert(data["bookmark"]==nil && (data["file-data"] as! [String:Any])["_CFURLString"] as! String == destination.absoluteString)
assert(DockEntries.replacing([neighbor],knownPaths:[],target:destination).count==2)
print("PASS: install/overwrite/repeat/newer-version guard/rollback/invalid bundle/symlink/Dock/data preservation")
'''
with tempfile.TemporaryDirectory(prefix='feiyu installer test ') as temp:
    root=Path(temp);(root/'main.swift').write_text(TEST)
    subprocess.run(['xcrun','swiftc',str(HERE/'installer/InstallCore.swift'),str(root/'main.swift'),'-o',str(root/'test')],check=True)
    subprocess.run([str(root/'test'),str(root)],check=True,timeout=25)
