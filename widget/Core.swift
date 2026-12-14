// Core of the widget: the service list, the resource sampler and start/stop of the services.
//
// No UI in here, so `GoriMouse --selftest` can drive the same code from a terminal.
// Resource use is measured per service as the share of the whole laptop: CPU time of its
// process tree divided by all cores, and its memory footprint divided by physical RAM. The
// gauge shows the larger of the two.

import Foundation
import Darwin
import AppKit

// MARK: - Config

struct ServiceDef: Codable, Identifiable {
  var id: String
  var name: String
  var detail: String
  var ports: [Int]
  var command: String
  var openUrl: String?
  var openAfterStart: Bool
  var measureMatch: [String]
  var killMatch: [String]
  var ollamaUnload: Bool
  /// Optional clean shutdown run before the generic SIGTERM/SIGKILL pass (e.g. `pg_ctl stop` for a database).
  var stopCommand: String?

  enum CodingKeys: String, CodingKey {
    case id, name, detail, ports, command, openUrl, openAfterStart, measureMatch, killMatch, ollamaUnload, stopCommand
  }

  init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    id = try c.decode(String.self, forKey: .id)
    name = try c.decode(String.self, forKey: .name)
    detail = try c.decodeIfPresent(String.self, forKey: .detail) ?? ""
    ports = try c.decodeIfPresent([Int].self, forKey: .ports) ?? []
    command = try c.decode(String.self, forKey: .command)
    openUrl = try c.decodeIfPresent(String.self, forKey: .openUrl)
    openAfterStart = try c.decodeIfPresent(Bool.self, forKey: .openAfterStart) ?? false
    measureMatch = try c.decodeIfPresent([String].self, forKey: .measureMatch) ?? []
    killMatch = try c.decodeIfPresent([String].self, forKey: .killMatch) ?? []
    ollamaUnload = try c.decodeIfPresent(Bool.self, forKey: .ollamaUnload) ?? false
    stopCommand = try c.decodeIfPresent(String.self, forKey: .stopCommand)
  }
}

struct WidgetConfig: Codable {
  var thresholdPercent: Double
  var gaugeMaxPercent: Double
  var services: [ServiceDef]
}

let configPath: String = ProcessInfo.processInfo.environment["GORIMOUSE_CONFIG"]
  ?? NSHomeDirectory() + "/Library/Application Support/GoriMouse/services.json"

/// Re-read on every tick so an edit of services.json applies without restarting the widget.
func loadConfig() -> WidgetConfig {
  let fallback = WidgetConfig(thresholdPercent: 20, gaugeMaxPercent: 50, services: [])
  guard let data = FileManager.default.contents(atPath: configPath) else { return fallback }
  let decoder = JSONDecoder()
  decoder.keyDecodingStrategy = .convertFromSnakeCase
  return (try? decoder.decode(WidgetConfig.self, from: data)) ?? fallback
}

// MARK: - Processes

struct Proc {
  let pid: Int32
  let ppid: Int32
  let command: String
}

func runTool(_ path: String, _ args: [String]) -> String {
  let p = Process()
  p.executableURL = URL(fileURLWithPath: path)
  p.arguments = args
  let pipe = Pipe()
  p.standardOutput = pipe
  p.standardError = FileHandle.nullDevice
  do { try p.run() } catch { return "" }
  let data = pipe.fileHandleForReading.readDataToEndOfFile()
  p.waitUntilExit()
  return String(decoding: data, as: UTF8.self)
}

func sampleProcesses() -> [Proc] {
  var out: [Proc] = []
  for line in runTool("/bin/ps", ["-axo", "pid=,ppid=,command="]).split(separator: "\n") {
    let parts = line.split(separator: " ", maxSplits: 2, omittingEmptySubsequences: true)
    guard parts.count == 3, let pid = Int32(parts[0]), let ppid = Int32(parts[1]) else { continue }
    out.append(Proc(pid: pid, ppid: ppid, command: String(parts[2])))
  }
  return out
}

/// port -> pids listening on it (TCP, any address).
func listeningPorts() -> [Int: [Int32]] {
  var result: [Int: [Int32]] = [:]
  var pid: Int32 = 0
  for line in runTool("/usr/sbin/lsof", ["-nP", "-iTCP", "-sTCP:LISTEN", "-F", "pn"]).split(separator: "\n") {
    if line.hasPrefix("p") { pid = Int32(line.dropFirst()) ?? 0 }
    else if line.hasPrefix("n"), let colon = line.lastIndex(of: ":"), let port = Int(line[line.index(after: colon)...]), pid > 0 {
      result[port, default: []].append(pid)
    }
  }
  return result
}

private var timebase: mach_timebase_info_data_t = {
  var t = mach_timebase_info_data_t()
  mach_timebase_info(&t)
  return t
}()

/// (cpu time in ns, memory footprint in bytes) of a process, nil when it is gone or not ours.
func usage(of pid: Int32) -> (UInt64, UInt64)? {
  var ru = rusage_info_v2()
  let rc = withUnsafeMutablePointer(to: &ru) {
    $0.withMemoryRebound(to: rusage_info_t?.self, capacity: 1) { proc_pid_rusage(pid, RUSAGE_INFO_V2, $0) }
  }
  guard rc == 0 else { return nil }
  let ticks = ru.ri_user_time &+ ru.ri_system_time
  return (ticks &* UInt64(timebase.numer) / UInt64(max(timebase.denom, 1)), ru.ri_phys_footprint)
}

/// A pattern is one or more parts joined by "&&"; all must hold (case-insensitive) for the command line.
/// A part starting with "^" must be the start of the command line (so a compiler that merely mentions an app's
/// path in its arguments is not mistaken for the app); any other part just has to occur in it.
func matches(_ command: String, _ patterns: [String]) -> Bool {
  let low = command.lowercased()
  return patterns.contains { pat in
    pat.lowercased().components(separatedBy: "&&").map { $0.trimmingCharacters(in: .whitespaces) }.allSatisfy { part in
      part.hasPrefix("^") ? low.hasPrefix(String(part.dropFirst())) : low.contains(part)
    }
  }
}

func closure(of roots: Set<Int32>, _ procs: [Proc]) -> Set<Int32> {
  var children: [Int32: [Int32]] = [:]
  for p in procs { children[p.ppid, default: []].append(p.pid) }
  var seen = roots
  var queue = Array(roots)
  while let next = queue.popLast() {
    for c in children[next] ?? [] where !seen.contains(c) { seen.insert(c); queue.append(c) }
  }
  return seen
}

// MARK: - State

struct ServiceState {
  var running = false
  var starting = false
  var cpuPercent = 0.0
  var ramBytes = 0.0
  var ramPercent = 0.0
  var pids: [Int32] = []
  var canStop = false
  var note = ""
  /// What the gauge shows: the larger share of the laptop (CPU or RAM), in percent.
  var value: Double { max(cpuPercent, ramPercent) }
}

let physicalMemory = Double(ProcessInfo.processInfo.physicalMemory)
let coreCount = Double(ProcessInfo.processInfo.activeProcessorCount)
let selfPid = ProcessInfo.processInfo.processIdentifier

final class Monitor: ObservableObject {
  @Published var states: [String: ServiceState] = [:]
  @Published var config = loadConfig()
  /// Called on the main queue when a service becomes reachable after a start from the widget.
  var onReady: ((ServiceDef) -> Void)?

  private let queue = DispatchQueue(label: "gorimouse.monitor")
  private var prevCPU: [Int32: UInt64] = [:]
  private var prevAt = Date()
  private let lock = NSLock()
  private var starting = Set<String>()
  private var notes: [String: String] = [:]
  private var alarmed = Set<String>()

  private func locked<T>(_ body: () -> T) -> T { lock.lock(); defer { lock.unlock() }; return body() }

  func tick() {
    queue.async { self.sample() }
  }

  private func sample() {
    let cfg = loadConfig()
    let procs = sampleProcesses()
    let ports = listeningPorts()
    let now = Date()
    let dt = max(now.timeIntervalSince(prevAt), 0.5)
    var cur: [Int32: UInt64] = [:]
    var mem: [Int32: UInt64] = [:]
    for p in procs where p.pid != selfPid {
      if let u = usage(of: p.pid) { cur[p.pid] = u.0; mem[p.pid] = u.1 }
    }
    var next: [String: ServiceState] = [:]
    for def in cfg.services {
      var roots = Set(def.ports.flatMap { ports[$0] ?? [] })
      let portsUp = !roots.isEmpty
      let killRoots = Set(procs.filter { matches($0.command, def.killMatch) && !$0.command.contains("GoriMouse") }.map { $0.pid })
      roots.formUnion(killRoots)
      roots.formUnion(procs.filter { matches($0.command, def.measureMatch) && !$0.command.contains("GoriMouse") }.map { $0.pid })
      roots.remove(selfPid)
      let set = closure(of: roots, procs)
      var cpuNs = 0.0
      var bytes = 0.0
      for pid in set {
        if let c = cur[pid], let before = prevCPU[pid], c >= before { cpuNs += Double(c - before) }
        bytes += Double(mem[pid] ?? 0)
      }
      var s = ServiceState()
      s.running = def.ports.isEmpty ? !killRoots.isEmpty : portsUp
      s.starting = locked { starting.contains(def.id) }
      s.cpuPercent = cpuNs / (dt * 1e9) / coreCount * 100
      s.ramBytes = bytes
      s.ramPercent = bytes / physicalMemory * 100
      s.pids = Array(set).sorted()
      s.canStop = s.running || (def.ollamaUnload && !ollamaLoadedModels().isEmpty)
      s.note = locked { notes[def.id] ?? "" }
      if s.running { s.starting = false; locked { _ = starting.remove(def.id) } }
      next[def.id] = s
    }
    prevCPU = cur
    prevAt = now
    // One log line each time a service crosses the threshold, so a past alarm can be traced afterwards.
    for def in cfg.services {
      let s = next[def.id] ?? ServiceState()
      let over = s.value > cfg.thresholdPercent
      if over != alarmed.contains(def.id) {
        if over { alarmed.insert(def.id) } else { alarmed.remove(def.id) }
        widgetLog(String(format: "%@ %@ %.0f%% (CPU %.0f%%, RAM %.0f%%), threshold %.0f%%", def.id, over ? "went over" : "back under", s.value, s.cpuPercent, s.ramPercent, cfg.thresholdPercent))
      }
    }
    DispatchQueue.main.async {
      self.config = cfg
      self.states = next
    }
  }

  // MARK: start

  /// Starts a service detached (own session, so it outlives the widget), then waits for its port.
  func start(_ def: ServiceDef, open: Bool = true, completion: (() -> Void)? = nil) {
    DispatchQueue.global().async {
      let fresh = self.locked { () -> Bool in
        if self.starting.contains(def.id) { return false }
        self.starting.insert(def.id)
        self.notes[def.id] = ""
        return true
      }
      guard fresh else { return }
      let log = NSHomeDirectory() + "/Library/Logs/GoriMouse"
      try? FileManager.default.createDirectory(atPath: log, withIntermediateDirectories: true)
      widgetLog("start \(def.id)")
      guard spawnDetached(def.command, log: log + "/\(def.id).log") != nil else {
        self.locked { self.starting.remove(def.id); self.notes[def.id] = "Could not run the command" }
        return
      }
      // A port decides "up"; a service without one (a GUI app) is up once a process matching kill_match exists.
      func isUp() -> Bool {
        if !def.ports.isEmpty { let p = listeningPorts(); return def.ports.contains { !(p[$0] ?? []).isEmpty } }
        return def.killMatch.isEmpty || sampleProcesses().contains { matches($0.command, def.killMatch) && !$0.command.contains("GoriMouse") }
      }
      var ready = false
      for _ in 0..<90 where !ready {
        Thread.sleep(forTimeInterval: 1)
        ready = isUp()
      }
      self.locked {
        self.starting.remove(def.id)
        if !ready { self.notes[def.id] = "Not up after 90 s, see ~/Library/Logs/GoriMouse/\(def.id).log" }
      }
      DispatchQueue.main.async {
        if ready {
          if open, def.openAfterStart, let u = def.openUrl, let url = URL(string: u) { NSWorkspace.shared.open(url) }
          self.onReady?(def)
        }
        completion?()
      }
      self.tick()
    }
  }

  // MARK: stop

  /// SIGTERM to the service's whole process tree, SIGKILL after 3 s for what is left, then unload Ollama models.
  /// Ollama itself is never killed: other things use it. Its memory is released by unloading the models.
  func stop(_ def: ServiceDef, completion: (() -> Void)? = nil) {
    DispatchQueue.global().async {
      if let cmd = def.stopCommand { runStopCommand(cmd, id: def.id) }
      let procs = sampleProcesses()
      let ports = listeningPorts()
      var roots = Set(def.ports.flatMap { ports[$0] ?? [] })
      roots.formUnion(procs.filter { matches($0.command, def.killMatch) && !$0.command.contains("GoriMouse") }.map { $0.pid })
      roots.remove(selfPid)
      let victims = closure(of: roots, procs).filter { $0 > 1 && $0 != selfPid }
      widgetLog("stop \(def.id) (\(victims.count) processes)")
      for pid in victims { kill(pid, SIGTERM) }
      if !victims.isEmpty { Thread.sleep(forTimeInterval: 3) }
      for pid in victims where kill(pid, 0) == 0 { kill(pid, SIGKILL) }
      if def.ollamaUnload { unloadOllama() }
      self.locked { self.notes[def.id] = "" }
      self.tick()
      DispatchQueue.main.async { completion?() }
    }
  }
}

// MARK: - Clean stop

/// Runs a service's `stop_command` through a login shell and waits for it (at most 40 s, then it is terminated),
/// so a database gets its proper shutdown before the generic kill pass looks for what is left.
func runStopCommand(_ command: String, id: String) {
  let p = Process()
  p.executableURL = URL(fileURLWithPath: "/bin/zsh")
  p.arguments = ["-lc", command]
  p.standardInput = FileHandle.nullDevice
  let logPath = NSHomeDirectory() + "/Library/Logs/GoriMouse/\(id).log"
  if let h = FileHandle(forWritingAtPath: logPath) ?? { FileManager.default.createFile(atPath: logPath, contents: nil); return FileHandle(forWritingAtPath: logPath) }() {
    h.seekToEndOfFile()
    p.standardOutput = h
    p.standardError = h
  }
  do { try p.run() } catch { widgetLog("stop_command \(id) could not run"); return }
  let deadline = Date().addingTimeInterval(40)
  while p.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.2) }
  if p.isRunning { p.terminate(); widgetLog("stop_command \(id) ran past 40 s and was terminated") }
}

// MARK: - Log

/// Appends one line to ~/Library/Logs/GoriMouse/widget.log.
func widgetLog(_ line: String) {
  let dir = NSHomeDirectory() + "/Library/Logs/GoriMouse"
  try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
  let stamp = ISO8601DateFormatter().string(from: Date())
  guard let data = "\(stamp) \(line)\n".data(using: .utf8) else { return }
  let path = dir + "/widget.log"
  if let h = FileHandle(forWritingAtPath: path) { h.seekToEndOfFile(); h.write(data); try? h.close() }
  else { FileManager.default.createFile(atPath: path, contents: data) }
}

// MARK: - Spawn

/// Runs `command` through a login shell in its own session; stdout and stderr go to `log`.
func spawnDetached(_ command: String, log: String) -> pid_t? {
  var attr: posix_spawnattr_t? = nil
  posix_spawnattr_init(&attr)
  posix_spawnattr_setflags(&attr, Int16(POSIX_SPAWN_SETSID))
  var actions: posix_spawn_file_actions_t? = nil
  posix_spawn_file_actions_init(&actions)
  posix_spawn_file_actions_addopen(&actions, 0, "/dev/null", O_RDONLY, 0)
  posix_spawn_file_actions_addopen(&actions, 1, log, O_WRONLY | O_CREAT | O_APPEND, 0o644)
  posix_spawn_file_actions_adddup2(&actions, 1, 2)
  defer { posix_spawnattr_destroy(&attr); posix_spawn_file_actions_destroy(&actions) }
  let args = ["/bin/zsh", "-lc", command]
  var cargs: [UnsafeMutablePointer<CChar>?] = args.map { strdup($0) } + [nil]
  defer { for p in cargs { free(p) } }
  var pid: pid_t = 0
  let rc = posix_spawn(&pid, "/bin/zsh", &actions, &attr, &cargs, environ)
  return rc == 0 ? pid : nil
}

// MARK: - Ollama

private func ollamaRequest(_ path: String, body: Data? = nil) -> Data? {
  guard let url = URL(string: "http://127.0.0.1:11434" + path) else { return nil }
  var req = URLRequest(url: url, timeoutInterval: 2)
  if let body = body { req.httpMethod = "POST"; req.httpBody = body }
  var result: Data?
  let sem = DispatchSemaphore(value: 0)
  URLSession.shared.dataTask(with: req) { data, _, _ in result = data; sem.signal() }.resume()
  _ = sem.wait(timeout: .now() + 3)
  return result
}

/// Names of the models Ollama currently holds in memory.
func ollamaLoadedModels() -> [String] {
  guard let data = ollamaRequest("/api/ps"),
        let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
        let models = json["models"] as? [[String: Any]] else { return [] }
  return models.compactMap { $0["name"] as? String }
}

/// keep_alive 0 makes Ollama drop the model from memory right away.
func unloadOllama() {
  for name in ollamaLoadedModels() {
    let body = try? JSONSerialization.data(withJSONObject: ["model": name, "keep_alive": 0])
    _ = ollamaRequest("/api/generate", body: body)
  }
}
