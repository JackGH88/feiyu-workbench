"""Compile a native lifecycle test without launching the UI or touching real users."""
from pathlib import Path
import subprocess
import sys
import tempfile
source=Path(__file__).with_name('main.swift').read_text().split('// Runs without AppKit')[0]
with tempfile.TemporaryDirectory(prefix='feiyu-native-test-') as directory:
    directory=Path(directory)
    test=source+r'''
let owner = Desktop()
let proc = Process()
proc.executableURL=URL(fileURLWithPath:CommandLine.arguments[1])
proc.arguments=["-c", "import subprocess,time; subprocess.Popen(['/bin/sleep','30'],start_new_session=True); time.sleep(30)"]
try proc.run()
owner.server=proc
Thread.sleep(forTimeInterval:0.5)
owner.trackOwned()
assert(!owner.ownedProcesses.isEmpty, "Detached child was not discovered")
let originals=owner.ownedProcesses
owner.ownedProcesses=originals.mapValues { _ in "wrong birth time" }
owner.signalOwned(SIGTERM)
for (pid,_) in originals {assert(kill(pid,0)==0, "Unverified PID must not be killed")}
owner.ownedProcesses=originals
owner.signalOwned(SIGTERM)
proc.terminate();proc.waitUntilExit()
Thread.sleep(forTimeInterval:0.5)
for (pid,_) in originals {assert(kill(pid,0) != 0, "Owned detached child still alive")}
print("native detached-child ownership and identity guard passed")
'''
    path=directory/'test.swift';path.write_text(test)
    binary=directory/'test'
    subprocess.run(['xcrun','swiftc',path,'-o',binary],check=True)
    subprocess.run([binary,sys.executable],check=True)
