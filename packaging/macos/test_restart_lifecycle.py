"""Native cleanup regression using isolated child processes, never port 18427."""
from pathlib import Path
import subprocess
import sys
import tempfile
source = Path(__file__).with_name('main.swift').read_text().split('// Runs without AppKit')[0]
test = r'''
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
func wait(_ condition: () -> Bool) {
    let end = Date().addingTimeInterval(8)
    while !condition() && Date() < end {RunLoop.current.run(until:Date().addingTimeInterval(0.05))}
    assert(condition(), "cleanup timed out")
}
for deadRoot in [false,true] {
    let owner = Desktop(); owner.cleanupGrace = 0.3
    let worker = Process(); worker.executableURL = URL(fileURLWithPath:CommandLine.arguments[1])
    worker.arguments = ["-c", "import subprocess,time,signal; subprocess.Popen(['" + CommandLine.arguments[1] + "','-c','import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(30)'],start_new_session=True); time.sleep(30)"]
    try worker.run(); owner.server = worker
    Thread.sleep(forTimeInterval:0.5); owner.trackOwned()
    assert(owner.ownedProcesses.count >= 2)
    let owned = owner.ownedProcesses
    if deadRoot {worker.terminate(); worker.waitUntilExit()}
    let unrelated = Process(); unrelated.executableURL = URL(fileURLWithPath:"/bin/sleep"); unrelated.arguments=["30"]; try unrelated.run()
    var completed = 0
    owner.cleanupService {ok in assert(ok); completed += 1}
    owner.cleanupService {ok in assert(ok); completed += 1}
    wait {completed == 2}
    assert(owner.ownedProcesses.isEmpty)
    let snapshot=owner.processSnapshot()
    for (pid,birth) in owned {assert(snapshot[pid]?.1 != birth, "owned process survived")}
    assert(unrelated.isRunning, "unrelated process was killed")
    unrelated.terminate(); unrelated.waitUntilExit()
}
print("PASS: live/dead root cleanup, detached stubborn child, joined cleanup, unrelated process preserved")
'''
with tempfile.TemporaryDirectory(prefix='feiyu-restart-test-') as tmp:
    path=Path(tmp)/'test.swift'; path.write_text(source+test)
    binary=Path(tmp)/'test'
    subprocess.run(['xcrun','swiftc',str(path),'-o',str(binary)],check=True)
    subprocess.run([str(binary),sys.executable],check=True,timeout=30)
