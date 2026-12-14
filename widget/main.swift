// GoriMouse: a menu bar widget for local services and the Office Board.
//
// Two parts in one menu bar app (no Dock icon):
//  1. A desktop-layer window with the live page at http://127.0.0.1:8060/ (the Office Board).
//     WidgetKit cannot host a live web view, so this is a plain AppKit window. Frame and zoom are remembered.
//  2. A menu bar button. Click it for the control panel (Core.swift / Panel.swift): start each service,
//     see its share of the laptop's resources on a speedometer, stop it. Right-click for window options.
//
// The widget itself may start at login, but it never starts a service by itself.

import Cocoa
import WebKit
import SwiftUI
import Combine

let pageURL = URL(string: "http://127.0.0.1:8060/")!
/// The window loads the page's focus view (only the office, scaled to the window), so it never overflows the window.
let widgetURL = URL(string: "http://127.0.0.1:8060/#focus")!
let defaults = UserDefaults.standard

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
  var window: NSWindow!
  var webView: WKWebView!
  var statusItem: NSStatusItem!
  var onTopItem: NSMenuItem!
  var popover: NSPopover!
  var normalIcon: NSImage?
  var alarmIcon: NSImage?
  let monitor = Monitor()
  let actions = PanelActions()
  var timer: Timer?
  var bag = Set<AnyCancellable>()

  var zoom: CGFloat {
    get { CGFloat(defaults.object(forKey: "zoom") as? Double ?? 0.6) }
    set { defaults.set(Double(newValue), forKey: "zoom"); webView.pageZoom = newValue }
  }

  var keepOnTop: Bool {
    get { defaults.bool(forKey: "keepOnTop") }
    set { defaults.set(newValue, forKey: "keepOnTop"); applyLevel() }
  }

  var officeShown: Bool {
    get { defaults.object(forKey: "officeShown") as? Bool ?? true }
    set { defaults.set(newValue, forKey: "officeShown"); actions.officeShown = newValue }
  }

  func applicationDidFinishLaunching(_ notification: Notification) {
    buildWindow()
    buildStatusItem()
    buildPopover()
    actions.officeShown = officeShown
    if officeShown { showOffice() } else { window.orderOut(nil) }

    monitor.onReady = { [weak self] def in if def.id == "office" { self?.reload() } }
    monitor.$states.receive(on: DispatchQueue.main).sink { [weak self] _ in self?.refreshStatusItem() }.store(in: &bag)
    monitor.tick()
    timer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in self?.monitor.tick() }
  }

  // MARK: office window

  func buildWindow() {
    let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
    let size = NSSize(width: 560, height: 380)
    let origin = NSPoint(x: screen.maxX - size.width - 20, y: screen.minY + 20)

    window = NSWindow(
      contentRect: NSRect(origin: origin, size: size),
      styleMask: [.titled, .resizable, .fullSizeContentView],
      backing: .buffered,
      defer: false
    )
    window.titlebarAppearsTransparent = true
    window.titleVisibility = .hidden
    window.isMovableByWindowBackground = true
    window.backgroundColor = NSColor(red: 0.08, green: 0.08, blue: 0.17, alpha: 1)
    window.collectionBehavior = [.canJoinAllSpaces, .stationary, .ignoresCycle, .fullScreenNone]
    window.hidesOnDeactivate = false
    window.setFrameAutosaveName("GoriMouseWidget")

    let config = WKWebViewConfiguration()
    config.websiteDataStore = .default()
    webView = WKWebView(frame: window.contentView!.bounds, configuration: config)
    webView.autoresizingMask = [.width, .height]
    webView.navigationDelegate = self
    webView.uiDelegate = self
    webView.pageZoom = zoom
    webView.setValue(false, forKey: "drawsBackground")

    // The titlebar is transparent and overlaps the page, so leave a thin strip
    // at the top for dragging the window instead of letting the page eat it.
    let container = NSView(frame: window.contentView!.bounds)
    container.autoresizingMask = [.width, .height]
    let strip: CGFloat = 22
    webView.frame = NSRect(x: 0, y: 0, width: container.bounds.width, height: container.bounds.height - strip)
    container.addSubview(webView)
    window.contentView = container
    applyLevel()
  }

  func applyLevel() {
    window.level = keepOnTop
      ? .floating
      : NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.desktopIconWindow)) + 1)
    onTopItem?.state = keepOnTop ? .on : .off
  }

  func showOffice() {
    fitToScreen()
    window.orderFront(nil)
    webView.load(URLRequest(url: widgetURL))
  }

  /// A remembered frame can be taller than the current screen (another display, or resized by hand):
  /// cap the size to the visible area and pull the window back inside it.
  func fitToScreen() {
    guard let visible = (window.screen ?? NSScreen.main)?.visibleFrame else { return }
    window.maxSize = NSSize(width: visible.width, height: visible.height)
    var f = window.frame
    f.size.width = min(f.width, visible.width)
    f.size.height = min(f.height, visible.height)
    f.origin.x = min(max(f.origin.x, visible.minX), visible.maxX - f.width)
    f.origin.y = min(max(f.origin.y, visible.minY), visible.maxY - f.height)
    if f != window.frame { window.setFrame(f, display: true) }
  }

  /// Hidden means unloaded too: the office page animates all the time and would keep using CPU.
  func hideOffice() {
    window.orderOut(nil)
    webView.loadHTMLString("", baseURL: nil)
  }

  @objc func toggleOffice() {
    officeShown.toggle()
    if officeShown { showOffice() } else { hideOffice() }
  }

  // MARK: menu bar

  /// Colour PNG from the app bundle (40 px = 20 pt @2x); nil when missing, so the symbol below is the fallback.
  func loadIcon(_ name: String) -> NSImage? {
    guard let url = Bundle.main.url(forResource: name, withExtension: "png"), let img = NSImage(contentsOf: url) else { return nil }
    img.size = NSSize(width: 20, height: 20)
    img.isTemplate = false
    return img
  }

  func buildStatusItem() {
    statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    normalIcon = loadIcon("menubar")
    alarmIcon = loadIcon("menubar-alarm")
    statusItem.button?.image = normalIcon ?? NSImage(systemSymbolName: "gauge.with.dots.needle.50percent", accessibilityDescription: "GoriMouse")
    statusItem.button?.imagePosition = .imageLeft
    statusItem.button?.target = self
    statusItem.button?.action = #selector(statusClicked(_:))
    statusItem.button?.sendAction(on: [.leftMouseUp, .rightMouseUp])
  }

  /// The icon shows the highest share among the services; red when one is over the threshold.
  func refreshStatusItem() {
    let cfg = monitor.config
    let top = cfg.services.compactMap { monitor.states[$0.id] }.filter { $0.running || $0.value >= 1 }.map { $0.value }.max()
    let alarm = (top ?? 0) > cfg.thresholdPercent
    if let normal = normalIcon, let red = alarmIcon {
      statusItem.button?.image = alarm ? red : normal  // colour icons cannot be tinted, so the alarm is a red dot
    } else {
      statusItem.button?.contentTintColor = alarm ? .systemRed : nil
    }
    if let top = top {
      statusItem.button?.attributedTitle = NSAttributedString(
        string: String(format: " %.0f%%", top),
        attributes: [.foregroundColor: alarm ? NSColor.systemRed : NSColor.labelColor, .font: NSFont.monospacedDigitSystemFont(ofSize: 12, weight: .semibold)]
      )
    } else {
      statusItem.button?.attributedTitle = NSAttributedString(string: "")
    }
  }

  @objc func statusClicked(_ sender: NSStatusBarButton) {
    if NSApp.currentEvent?.type == .rightMouseUp {
      statusItem.menu = buildMenu()
      statusItem.button?.performClick(nil)
      statusItem.menu = nil
      return
    }
    if popover.isShown {
      popover.performClose(nil)
    } else {
      monitor.tick()
      popover.show(relativeTo: sender.bounds, of: sender, preferredEdge: .minY)
      popover.contentViewController?.view.window?.makeKey()
    }
  }

  func buildPopover() {
    actions.toggleOffice = { [weak self] in self?.toggleOffice() }
    actions.reloadOffice = { [weak self] in self?.reload() }
    actions.openOfficeInBrowser = { NSWorkspace.shared.open(pageURL) }
    actions.zoomIn = { [weak self] in self?.zoomIn() }
    actions.zoomOut = { [weak self] in self?.zoomOut() }
    actions.quit = { NSApplication.shared.terminate(nil) }
    popover = NSPopover()
    popover.behavior = .transient
    popover.contentViewController = NSHostingController(rootView: PanelView(monitor: monitor, actions: actions))
  }

  func buildMenu() -> NSMenu {
    let menu = NSMenu()
    menu.addItem(withTitle: officeShown ? "Hide Office Board window" : "Show Office Board window", action: #selector(toggleOffice), keyEquivalent: "")
    menu.addItem(withTitle: "Reload Office Board", action: #selector(reload), keyEquivalent: "r")
    menu.addItem(withTitle: "Zoom In", action: #selector(zoomIn), keyEquivalent: "+")
    menu.addItem(withTitle: "Zoom Out", action: #selector(zoomOut), keyEquivalent: "-")
    menu.addItem(withTitle: "Open Office Board in browser", action: #selector(openInBrowser), keyEquivalent: "o")
    menu.addItem(.separator())
    onTopItem = menu.addItem(withTitle: "Always on top", action: #selector(toggleOnTop), keyEquivalent: "t")
    onTopItem.state = keepOnTop ? .on : .off
    menu.addItem(withTitle: "Reset position", action: #selector(resetPosition), keyEquivalent: "")
    menu.addItem(.separator())
    menu.addItem(withTitle: "Quit", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
    menu.items.forEach { if $0.action != #selector(NSApplication.terminate(_:)) { $0.target = self } }
    return menu
  }

  @objc func reload() { if officeShown { webView.load(URLRequest(url: widgetURL)) } }
  @objc func zoomIn() { zoom = min(zoom + 0.1, 2.0) }
  @objc func zoomOut() { zoom = max(zoom - 0.1, 0.3) }
  @objc func openInBrowser() { NSWorkspace.shared.open(pageURL) }
  @objc func toggleOnTop() { keepOnTop.toggle() }

  @objc func resetPosition() {
    let screen = NSScreen.main?.visibleFrame ?? .zero
    let size = NSSize(width: 560, height: 380)
    window.setFrame(NSRect(x: screen.maxX - size.width - 20, y: screen.minY + 20, width: size.width, height: size.height), display: true)
  }

  // The page opens claude:// deep links and may open new tabs. A web view
  // cannot handle either, so hand them to the system.
  func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
               decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
    if let url = navigationAction.request.url, let scheme = url.scheme,
       scheme != "http", scheme != "https", scheme != "about" {
      NSWorkspace.shared.open(url)
      decisionHandler(.cancel)
      return
    }
    decisionHandler(.allow)
  }

  func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
               for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
    if let url = navigationAction.request.url { NSWorkspace.shared.open(url) }
    return nil
  }

  // The server may be down (it is started from the panel). Keep retrying quietly until it answers.
  func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
    retrySoon()
  }

  func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
    retrySoon()
  }

  func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
    retrySoon()
  }

  func retrySoon() {
    guard officeShown else { return }
    webView.loadHTMLString(
      "<body style='margin:0;display:grid;place-items:center;height:100vh;background:#14152b;color:#9aa0c8;font:13px ui-monospace,monospace'>The Office Board is not running. Start it from the menu bar button.</body>",
      baseURL: nil
    )
    DispatchQueue.main.asyncAfter(deadline: .now() + 10) { [weak self] in self?.reload() }
  }
}

// MARK: - Terminal self test (no window)

/// `GoriMouse --selftest [start|stop <id>]` prints the sampled state; `--render <png>` draws the panel.
@MainActor func runSelfTest(_ args: [String]) {
  let m = Monitor()
  func pump(_ s: Double) { RunLoop.main.run(until: Date().addingTimeInterval(s)) }
  func report() {
    for def in m.config.services {
      let s = m.states[def.id] ?? ServiceState()
      print(String(format: "%@ running=%@ starting=%@ cpu=%.1f%% ram=%.2fGB(%.1f%%) value=%.1f%% canStop=%@ pids=%d %@",
                   def.id, "\(s.running)", "\(s.starting)", s.cpuPercent, s.ramBytes / 1_073_741_824, s.ramPercent, s.value,
                   "\(s.canStop)", s.pids.count, s.note))
    }
  }
  m.tick(); pump(1.5); m.tick(); pump(1.5)
  if let i = args.firstIndex(of: "start"), i + 1 < args.count, let def = m.config.services.first(where: { $0.id == args[i + 1] }) {
    print("start \(def.id)")
    var done = false
    m.start(def, open: false) { done = true }
    while !done { pump(0.5) }
    pump(2.5); m.tick(); pump(1.5)
  }
  if let i = args.firstIndex(of: "stop"), i + 1 < args.count, let def = m.config.services.first(where: { $0.id == args[i + 1] }) {
    print("stop \(def.id)")
    var done = false
    m.stop(def) { done = true }
    while !done { pump(0.5) }
    pump(1); m.tick(); pump(1.5)
  }
  if let i = args.firstIndex(of: "--render"), i + 1 < args.count {
    let path = args[i + 1]
    let renderer = ImageRenderer(content: PanelView(monitor: m, actions: PanelActions()).background(Color(white: 0.16)).environment(\.colorScheme, .dark))
    renderer.scale = 2
    if let img = renderer.nsImage, let tiff = img.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff),
       let png = rep.representation(using: .png, properties: [:]) {
      try? png.write(to: URL(fileURLWithPath: path))
      print("rendered \(path)")
    } else { print("render failed") }
  }
  report()
}

if CommandLine.arguments.contains("--selftest") || CommandLine.arguments.contains("--render") {
  NSApplication.shared.setActivationPolicy(.prohibited)
  MainActor.assumeIsolated { runSelfTest(CommandLine.arguments) }
  exit(0)
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
