import SwiftUI
import AppKit

// MARK: - Model
struct CapturedItem: Identifiable, Equatable {
    let id = UUID()
    let filename: String
    let time: String
    let size: String
    let url: URL
}

// MARK: - Manager / ViewModel
class ScreenshotManager: ObservableObject {
    @Published var destinationFolder: URL {
        didSet {
            UserDefaults.standard.set(destinationFolder.path, forKey: "AutoScreenshot_DestFolder")
        }
    }
    @Published var intervalSeconds: Int {
        didSet {
            UserDefaults.standard.set(intervalSeconds, forKey: "AutoScreenshot_Interval")
        }
    }
    @Published var isRunning: Bool = false
    @Published var countdown: Int = 60
    @Published var totalCaptured: Int = 0
    @Published var recentItems: [CapturedItem] = []
    @Published var playSound: Bool {
        didSet {
            UserDefaults.standard.set(playSound, forKey: "AutoScreenshot_PlaySound")
        }
    }
    @Published var lastErrorMessage: String? = nil
    
    private var timer: Timer?
    
    init() {
        // Load saved folder or default to ~/Pictures/Screenshots
        if let savedPath = UserDefaults.standard.string(forKey: "AutoScreenshot_DestFolder"),
           FileManager.default.fileExists(atPath: savedPath) {
            self.destinationFolder = URL(fileURLWithPath: savedPath)
        } else {
            let pictures = FileManager.default.urls(for: .picturesDirectory, in: .userDomainMask).first!
            let defaultFolder = pictures.appendingPathComponent("Screenshots")
            try? FileManager.default.createDirectory(at: defaultFolder, withIntermediateDirectories: true)
            self.destinationFolder = defaultFolder
        }
        
        // Load saved interval (default 60s)
        let savedInterval = UserDefaults.standard.integer(forKey: "AutoScreenshot_Interval")
        let initialInterval = savedInterval >= 5 ? savedInterval : 60
        self.intervalSeconds = initialInterval
        self.countdown = initialInterval
        
        // Load saved sound preference
        self.playSound = UserDefaults.standard.bool(forKey: "AutoScreenshot_PlaySound")
    }
    
    func selectFolder() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.canCreateDirectories = true
        panel.prompt = "Choose Folder"
        panel.message = "Choose the folder where screenshots are saved:"
        panel.directoryURL = destinationFolder
        
        if panel.runModal() == .OK, let selectedUrl = panel.url {
            self.destinationFolder = selectedUrl
        }
    }
    
    func openFolderInFinder() {
        NSWorkspace.shared.open(destinationFolder)
    }
    
    func revealItem(_ item: CapturedItem) {
        NSWorkspace.shared.activateFileViewerSelecting([item.url])
    }
    
    func clearHistory() {
        recentItems.removeAll()
    }
    
    func start() {
        guard !isRunning else { return }
        isRunning = true
        countdown = intervalSeconds
        lastErrorMessage = nil
        
        // Take the first screenshot as soon as it starts
        takeScreenshot()
        
        // Countdown timer, ticking every second
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            guard let self = self, self.isRunning else { return }
            if self.countdown > 1 {
                self.countdown -= 1
            } else {
                self.countdown = self.intervalSeconds
                self.takeScreenshot()
            }
        }
    }
    
    func stop() {
        isRunning = false
        timer?.invalidate()
        timer = nil
        countdown = intervalSeconds
    }
    
    private func takeScreenshot() {
        let dest = self.destinationFolder
        DispatchQueue.global(qos: .userInitiated).async {
            let formatter = DateFormatter()
            formatter.dateFormat = "yyyyMMdd_HHmmss"
            let timeString = formatter.string(from: Date())
            let filename = "screenshot_\(timeString).png"
            let fileUrl = dest.appendingPathComponent(filename)
            
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
            process.arguments = ["-x", fileUrl.path]
            
            do {
                try process.run()
                process.waitUntilExit()
                
                if process.terminationStatus == 0 {
                    let timeFmt = DateFormatter()
                    timeFmt.dateFormat = "HH:mm:ss"
                    let currentTime = timeFmt.string(from: Date())
                    
                    var sizeStr = "-"
                    if let attrs = try? FileManager.default.attributesOfItem(atPath: fileUrl.path),
                       let bytes = attrs[.size] as? Int64 {
                        let mb = Double(bytes) / (1024.0 * 1024.0)
                        sizeStr = String(format: "%.2f MB", mb)
                    }
                    
                    DispatchQueue.main.async {
                        self.totalCaptured += 1
                        let item = CapturedItem(filename: filename, time: currentTime, size: sizeStr, url: fileUrl)
                        self.recentItems.insert(item, at: 0)
                        if self.recentItems.count > 20 {
                            self.recentItems.removeLast()
                        }
                        
                        if self.playSound {
                            NSSound(named: "Tink")?.play()
                        }
                    }
                } else {
                    DispatchQueue.main.async {
                        self.lastErrorMessage = "Could not capture the screen (check the Screen Recording permission in System Settings)."
                    }
                }
            } catch {
                DispatchQueue.main.async {
                    self.lastErrorMessage = "Error: \(error.localizedDescription)"
                }
            }
        }
    }
}

// MARK: - Main UI View
struct ContentView: View {
    @StateObject private var manager = ScreenshotManager()
    let presets = [10, 30, 60, 120, 300, 600]
    
    func formatPresetLabel(_ sec: Int) -> String {
        if sec < 60 { return "\(sec) s" }
        let mins = sec / 60
        return "\(mins) min"
    }
    
    var body: some View {
        VStack(spacing: 14) {
            // App Header
            HStack(spacing: 12) {
                ZStack {
                    LinearGradient(
                        colors: [Color.blue, Color(red: 0.45, green: 0.25, blue: 0.95)],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                    .frame(width: 46, height: 46)
                    .clipShape(RoundedRectangle(cornerRadius: 11, style: .continuous))
                    .shadow(color: Color.blue.opacity(0.3), radius: 4, y: 2)
                    
                    Image(systemName: "camera.viewfinder")
                        .font(.system(size: 24, weight: .semibold))
                        .foregroundColor(.white)
                }
                
                VStack(alignment: .leading, spacing: 2) {
                    Text("Auto Screenshot")
                        .font(.system(size: 16, weight: .bold))
                    Text("Automatic periodic screenshots")
                        .font(.system(size: 11))
                        .foregroundColor(.secondary)
                }
                
                Spacer()
                
                // Status Pill
                HStack(spacing: 6) {
                    Circle()
                        .fill(manager.isRunning ? Color.green : Color.secondary.opacity(0.4))
                        .frame(width: 8, height: 8)
                    Text(manager.isRunning ? "Running" : "Standby")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundColor(manager.isRunning ? .green : .secondary)
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .background(manager.isRunning ? Color.green.opacity(0.12) : Color.secondary.opacity(0.1))
                .clipShape(Capsule())
            }
            .padding(.top, 2)
            
            Divider()
            
            // Section 1: Save location
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Label("Save Location", systemImage: "folder.fill")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundColor(.blue)
                    Spacer()
                }
                
                HStack(spacing: 8) {
                    Image(systemName: "folder")
                        .foregroundColor(.secondary)
                        .font(.system(size: 12))
                    
                    Text(manager.destinationFolder.path)
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundColor(.primary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                    
                    Spacer()
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 7)
                .background(Color(NSColor.controlBackgroundColor))
                .cornerRadius(6)
                .overlay(
                    RoundedRectangle(cornerRadius: 6)
                        .stroke(Color.secondary.opacity(0.15), lineWidth: 1)
                )
                
                HStack(spacing: 10) {
                    Button(action: {
                        manager.selectFolder()
                    }) {
                        Label("Choose Folder...", systemImage: "ellipsis")
                            .font(.system(size: 11))
                    }
                    .disabled(manager.isRunning)
                    
                    Spacer()
                    
                    Button(action: {
                        manager.openFolderInFinder()
                    }) {
                        Label("Show in Finder", systemImage: "arrow.up.forward.app")
                            .font(.system(size: 11))
                    }
                }
            }
            .padding(12)
            .background(Color.secondary.opacity(0.05))
            .cornerRadius(10)
            
            // Section 2: Interval
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Label("Interval", systemImage: "timer")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundColor(.orange)
                    
                    Spacer()
                    
                    Text("\(manager.intervalSeconds) seconds (\(String(format: "%.1f", Double(manager.intervalSeconds) / 60.0)) minutes)")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundColor(.secondary)
                }
                
                // Preset Buttons
                HStack(spacing: 6) {
                    ForEach(presets, id: \.self) { sec in
                        Button(action: {
                            if !manager.isRunning {
                                manager.intervalSeconds = sec
                            }
                        }) {
                            Text(formatPresetLabel(sec))
                                .font(.system(size: 11, weight: manager.intervalSeconds == sec ? .bold : .regular))
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 6)
                                .background(manager.intervalSeconds == sec ? Color.accentColor : Color.secondary.opacity(0.08))
                                .foregroundColor(manager.intervalSeconds == sec ? .white : .primary)
                                .cornerRadius(6)
                        }
                        .buttonStyle(.plain)
                        .disabled(manager.isRunning)
                    }
                }
                
                // Stepper + Custom Number Input
                HStack(spacing: 8) {
                    Text("Custom:")
                        .font(.system(size: 11))
                        .foregroundColor(.secondary)
                    
                    Stepper("", value: $manager.intervalSeconds, in: 5...7200, step: 5)
                        .labelsHidden()
                        .disabled(manager.isRunning)
                    
                    TextField("", value: $manager.intervalSeconds, format: .number)
                        .textFieldStyle(.roundedBorder)
                        .frame(width: 65)
                        .multilineTextAlignment(.center)
                        .font(.system(size: 11))
                        .disabled(manager.isRunning)
                    
                    Text("seconds")
                        .font(.system(size: 11))
                        .foregroundColor(.secondary)
                    
                    Spacer()
                }
            }
            .padding(12)
            .background(Color.secondary.opacity(0.05))
            .cornerRadius(10)
            
            // Section 3: Live Countdown & Stats Card
            if manager.isRunning {
                VStack(spacing: 8) {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Next screenshot in")
                                .font(.system(size: 10))
                                .foregroundColor(.secondary)
                            Text("\(manager.countdown) s")
                                .font(.system(size: 24, weight: .bold, design: .rounded))
                                .foregroundColor(.accentColor)
                        }
                        
                        Spacer()
                        
                        VStack(alignment: .trailing, spacing: 2) {
                            Text("Total Captured")
                                .font(.system(size: 10))
                                .foregroundColor(.secondary)
                            Text("\(manager.totalCaptured)")
                                .font(.system(size: 24, weight: .bold, design: .rounded))
                                .foregroundColor(.primary)
                        }
                    }
                    
                    ProgressView(
                        value: Double(manager.intervalSeconds - manager.countdown),
                        total: Double(manager.intervalSeconds)
                    )
                    .progressViewStyle(.linear)
                }
                .padding(12)
                .background(Color.accentColor.opacity(0.08))
                .cornerRadius(10)
            }
            
            // Error message (if any)
            if let errorMsg = manager.lastErrorMessage {
                HStack {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .foregroundColor(.red)
                    Text(errorMsg)
                        .font(.system(size: 10))
                        .foregroundColor(.red)
                    Spacer()
                }
                .padding(8)
                .background(Color.red.opacity(0.1))
                .cornerRadius(6)
            }
            
            // Section 4: Main Action Button
            Button(action: {
                if manager.isRunning {
                    manager.stop()
                } else {
                    manager.start()
                }
            }) {
                HStack(spacing: 8) {
                    Image(systemName: manager.isRunning ? "stop.fill" : "play.fill")
                        .font(.system(size: 14, weight: .bold))
                    Text(manager.isRunning ? "Stop Auto Screenshot" : "Start Auto Screenshot")
                        .font(.system(size: 13, weight: .bold))
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 11)
                .background(
                    manager.isRunning
                        ? LinearGradient(colors: [Color.red, Color(red: 0.85, green: 0.1, blue: 0.2)], startPoint: .top, endPoint: .bottom)
                        : LinearGradient(colors: [Color.accentColor, Color.blue], startPoint: .top, endPoint: .bottom)
                )
                .foregroundColor(.white)
                .cornerRadius(8)
                .shadow(
                    color: (manager.isRunning ? Color.red : Color.accentColor).opacity(0.25),
                    radius: 4,
                    y: 2
                )
            }
            .buttonStyle(.plain)
            
            // Section 5: Activity Log & Options
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text("This Session (\(manager.recentItems.count))")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundColor(.secondary)
                    
                    Spacer()
                    
                    Toggle(isOn: $manager.playSound) {
                        Text("Camera sound")
                            .font(.system(size: 10))
                            .foregroundColor(.secondary)
                    }
                    .toggleStyle(.checkbox)
                    
                    if !manager.recentItems.isEmpty {
                        Button("Clear") {
                            manager.clearHistory()
                        }
                        .font(.system(size: 10))
                        .buttonStyle(.plain)
                        .foregroundColor(.secondary)
                    }
                }
                
                if manager.recentItems.isEmpty {
                    VStack(spacing: 4) {
                        Image(systemName: "photo.on.rectangle.angled")
                            .font(.system(size: 20))
                            .foregroundColor(.secondary.opacity(0.4))
                        Text("No screenshots taken yet")
                            .font(.system(size: 11))
                            .foregroundColor(.secondary)
                    }
                    .frame(maxWidth: .infinity)
                    .frame(height: 100)
                } else {
                    ScrollView {
                        LazyVStack(spacing: 4) {
                            ForEach(manager.recentItems) { item in
                                HStack(spacing: 8) {
                                    Image(systemName: "photo")
                                        .foregroundColor(.secondary)
                                        .font(.system(size: 11))
                                    
                                    Text(item.filename)
                                        .font(.system(size: 10, design: .monospaced))
                                        .lineLimit(1)
                                    
                                    Spacer()
                                    
                                    Text(item.time)
                                        .font(.system(size: 10))
                                        .foregroundColor(.secondary)
                                    
                                    Text(item.size)
                                        .font(.system(size: 10))
                                        .foregroundColor(.secondary)
                                    
                                    Button(action: {
                                        manager.revealItem(item)
                                    }) {
                                        Image(systemName: "magnifyingglass.circle.fill")
                                            .foregroundColor(.blue)
                                            .font(.system(size: 13))
                                    }
                                    .buttonStyle(.plain)
                                    .help("Show file in Finder")
                                }
                                .padding(.horizontal, 8)
                                .padding(.vertical, 4)
                                .background(Color.secondary.opacity(0.04))
                                .cornerRadius(5)
                            }
                        }
                    }
                    .frame(height: 115)
                }
            }
            .padding(12)
            .background(Color.secondary.opacity(0.05))
            .cornerRadius(10)
        }
        .padding(16)
        .frame(width: 440, height: 580)
    }
}

// MARK: - App Delegate
class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }
}

// MARK: - App Entry Point
@main
struct AutoScreenshotApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var appDelegate
    
    var body: some Scene {
        Window("Auto Screenshot", id: "main") {
            ContentView()
        }
        .windowResizability(.contentSize)
    }
}
