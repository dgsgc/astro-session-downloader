// asd-launcher: what the app's background item runs (launchd starts it at login, and again if
// it stops). It runs the bundled Python:
//
//     python3 -m asd --config "~/Library/Application Support/Astro Session Downloader/config.toml" serve --no-browser
//
// in that folder, so the log, the run history and the per-run logs land there too. The service
// keeps the Mac awake itself, but only while a download runs.
//
// Because launchd starts this program from inside the app, macOS asks for access to an external
// drive or the local network in the app's name, which a Python run from source can't do.

import Foundation

let fm = FileManager.default
let support = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
let data = support.appendingPathComponent("Astro Session Downloader", isDirectory: true)
try? fm.createDirectory(at: data, withIntermediateDirectories: true)

let resources = Bundle.main.resourceURL!
let python = resources.appendingPathComponent("python/bin/python3")

// Console output (Python errors before logging starts).
let console = data.appendingPathComponent("console.log")
if let size = (try? fm.attributesOfItem(atPath: console.path))?[.size] as? Int, size > 1_000_000 {
    try? fm.removeItem(at: console)
}
if !fm.fileExists(atPath: console.path) { fm.createFile(atPath: console.path, contents: nil) }
let out = try FileHandle(forWritingTo: console)
out.seekToEndOfFile()

func note(_ s: String) {
    let line = ISO8601DateFormatter().string(from: Date()) + " launcher: " + s + "\n"
    out.write(line.data(using: .utf8)!)
}

let config = data.appendingPathComponent("config.toml")
let p = Process()
p.executableURL = python
p.arguments = ["-m", "asd", "--config", config.path, "serve", "--no-browser"]
p.currentDirectoryURL = data
var env = ProcessInfo.processInfo.environment
env["PYTHONPATH"] = resources.path              // the asd package
env["PYTHONNOUSERSITE"] = "1"                    // ignore any Python packages the user installed
env["PYTHONDONTWRITEBYTECODE"] = "1"             // the app is signed: never write inside it
env["PYTHONUNBUFFERED"] = "1"
env["ASD_APP"] = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "?"
p.environment = env
p.standardOutput = out
p.standardError = out

// Pass a stop from launchd (or the app) on to Python, so a download in progress ends cleanly.
for sig in [SIGTERM, SIGINT] {
    signal(sig, SIG_IGN)
    let src = DispatchSource.makeSignalSource(signal: sig, queue: .main)
    src.setEventHandler { if p.isRunning { kill(p.processIdentifier, SIGTERM) } }
    src.resume()
    _ = Unmanaged.passRetained(src as AnyObject)
}

p.terminationHandler = { proc in
    note("stopped (status \(proc.terminationStatus))")
    exit(proc.terminationStatus)                // launchd starts it again if it should be running
}

do {
    note("starting")
    try p.run()
} catch {
    note("couldn't start Python: \(error)")
    exit(1)
}
dispatchMain()
