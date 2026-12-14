// The control panel shown from the menu bar item: one card per service with a speedometer of its
// share of the laptop's resources, a start button and a stop button. A card turns red when the
// service uses more than the threshold (20 % by default) of the laptop.

import SwiftUI

final class PanelActions: ObservableObject {
  var toggleOffice: () -> Void = {}
  var reloadOffice: () -> Void = {}
  var openOfficeInBrowser: () -> Void = {}
  var zoomIn: () -> Void = {}
  var zoomOut: () -> Void = {}
  var quit: () -> Void = {}
  @Published var officeShown = true
}

struct GaugeView: View {
  let value: Double
  let threshold: Double
  let maxValue: Double
  let dim: Bool

  var tint: Color {
    if dim { return .gray }
    return value > threshold ? .red : (value > threshold * 0.7 ? .orange : .green)
  }

  var body: some View {
    let frac = min(max(value / maxValue, 0), 1)
    let tickFrac = min(threshold / maxValue, 1)
    VStack(spacing: 0) {
      ZStack {
        Circle().trim(from: 0, to: 0.5).rotation(.degrees(180))
          .stroke(Color.gray.opacity(0.25), style: StrokeStyle(lineWidth: 10, lineCap: .round))
          .padding(7)
        Circle().trim(from: 0, to: 0.5 * frac).rotation(.degrees(180))
          .stroke(tint, style: StrokeStyle(lineWidth: 9, lineCap: .round))
          .padding(7)
        Canvas { ctx, size in
          let c = CGPoint(x: size.width / 2, y: size.height / 2)
          func point(_ f: Double, _ r: Double) -> CGPoint {
            let a = Double.pi * (1 - f)
            return CGPoint(x: c.x + r * cos(a), y: c.y - r * sin(a))
          }
          var tick = Path()
          tick.move(to: point(tickFrac, 33)); tick.addLine(to: point(tickFrac, 49))
          ctx.stroke(tick, with: .color(.red.opacity(0.9)), lineWidth: 2)
          var needle = Path()
          needle.move(to: c); needle.addLine(to: point(frac, 36))
          ctx.stroke(needle, with: .color(dim ? .gray : .primary), style: StrokeStyle(lineWidth: 3, lineCap: .round))
          ctx.fill(Path(ellipseIn: CGRect(x: c.x - 5, y: c.y - 5, width: 10, height: 10)), with: .color(dim ? .gray : .primary))
        }
      }
      .frame(width: 100, height: 100)
      .frame(height: 55, alignment: .top)
      .clipped()
      Text(String(format: "%.0f%%", value))
        .font(.system(size: 15, weight: .bold, design: .rounded))
        .monospacedDigit()
        .foregroundColor(tint)
    }
    .frame(width: 100)
  }
}

struct ServiceRow: View {
  let def: ServiceDef
  let state: ServiceState
  let threshold: Double
  let maxValue: Double
  let onStart: () -> Void
  let onStop: () -> Void
  let onOpen: () -> Void

  var alarm: Bool { state.value > threshold }

  var statusColor: Color { state.starting ? .orange : (state.running ? .green : .gray) }
  var statusText: String { state.starting ? "Starting…" : (state.running ? "Running" : "Stopped") }

  var body: some View {
    HStack(alignment: .center, spacing: 10) {
      GaugeView(value: state.value, threshold: threshold, maxValue: maxValue, dim: !state.running && state.value < 1)
      VStack(alignment: .leading, spacing: 4) {
        HStack(spacing: 6) {
          Circle().fill(statusColor).frame(width: 8, height: 8)
          Text(def.name).font(.system(size: 13, weight: .semibold))
          Text(statusText).font(.caption).foregroundStyle(.secondary)
        }
        Text(def.detail).font(.caption).foregroundStyle(.secondary).lineLimit(2).fixedSize(horizontal: false, vertical: true)
        Text(String(format: "CPU %.0f%% · RAM %.1f GB (%.0f%%)", state.cpuPercent, state.ramBytes / 1_073_741_824, state.ramPercent))
          .font(.caption.monospacedDigit())
        if alarm {
          Text(String(format: "Over %.0f%% of the laptop's resources", threshold))
            .font(.caption.bold()).foregroundColor(.red)
        }
        if !state.note.isEmpty {
          Text(state.note).font(.caption).foregroundColor(.orange).fixedSize(horizontal: false, vertical: true)
        }
        HStack(spacing: 6) {
          if state.starting {
            ProgressView().controlSize(.small)
          } else if !state.running {
            Button(def.openAfterStart ? "Start & open" : "Start", action: onStart)
              .buttonStyle(.borderedProminent).tint(.green)
          } else if def.openUrl != nil {
            Button("Open", action: onOpen).buttonStyle(.bordered)
          }
          if state.canStop && !state.starting {
            if alarm {
              Button("Stop", action: onStop).buttonStyle(.borderedProminent).tint(.red)
            } else {
              Button("Stop", action: onStop).buttonStyle(.bordered)
            }
          }
        }
        .controlSize(.small)
        .padding(.top, 2)
      }
      Spacer(minLength: 0)
    }
    .padding(8)
    .background(RoundedRectangle(cornerRadius: 12).fill(alarm ? Color.red.opacity(0.10) : Color.primary.opacity(0.05)))
    .overlay(RoundedRectangle(cornerRadius: 12).stroke(alarm ? Color.red : Color.clear, lineWidth: 1.5))
  }
}

struct PanelView: View {
  @ObservedObject var monitor: Monitor
  @ObservedObject var actions: PanelActions

  var total: Double {
    monitor.config.services.reduce(0) { $0 + (monitor.states[$1.id]?.value ?? 0) }
  }

  /// Room left for the cards: the visible screen minus the header, footer, padding and the menu bar gap.
  var maxListHeight: CGFloat { max(180, (NSScreen.main?.visibleFrame.height ?? 700) - 150) }

  func cards(_ cfg: WidgetConfig) -> some View {
    VStack(spacing: 8) {
      ForEach(cfg.services) { def in
        ServiceRow(
          def: def,
          state: monitor.states[def.id] ?? ServiceState(),
          threshold: cfg.thresholdPercent,
          maxValue: cfg.gaugeMaxPercent,
          onStart: { monitor.start(def) },
          onStop: { monitor.stop(def) },
          onOpen: { if let u = def.openUrl, let url = URL(string: u) { NSWorkspace.shared.open(url) } }
        )
      }
    }
  }

  var body: some View {
    let cfg = monitor.config
    VStack(spacing: 8) {
      HStack {
        Text("GoriMouse").font(.system(size: 15, weight: .bold))
        Spacer()
        Text(String(format: "Total %.0f%%", total))
          .font(.caption.bold().monospacedDigit())
          .padding(.horizontal, 8).padding(.vertical, 2)
          .background(Capsule().fill(total > cfg.thresholdPercent ? Color.red.opacity(0.85) : Color.gray.opacity(0.2)))
          .foregroundColor(total > cfg.thresholdPercent ? .white : .primary)
          .help("Combined use of all services, as a share of the laptop's resources")
      }
      // The cards scroll instead of making the popover taller than the screen.
      ViewThatFits(in: .vertical) {
        cards(cfg)
        ScrollView(.vertical, showsIndicators: false) { cards(cfg) }
      }
      .frame(maxHeight: maxListHeight)
      HStack {
        Text("Turns red when a service uses more than \(Int(cfg.thresholdPercent))% of the laptop's CPU or RAM.")
          .font(.caption2).foregroundStyle(.secondary)
        Spacer()
        Menu {
          Button(actions.officeShown ? "Hide Office Board window" : "Show Office Board window") { actions.toggleOffice() }
          Button("Reload Office Board") { actions.reloadOffice() }
          Button("Open Office Board in browser") { actions.openOfficeInBrowser() }
          Divider()
          Button("Zoom in on Office Board window") { actions.zoomIn() }
          Button("Zoom out of Office Board window") { actions.zoomOut() }
          Divider()
          Button("Quit GoriMouse") { actions.quit() }
        } label: { Image(systemName: "ellipsis.circle") }
        .menuStyle(.borderlessButton).fixedSize()
      }
    }
    .padding(12)
    .frame(width: 410)
  }
}
