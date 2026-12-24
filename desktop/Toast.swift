import AppKit

/// A small floating notice that never takes focus. Shows a manual update check's progress. See docs/specs/app-updates.md.
@MainActor
final class Toast {
    private let panel: NSPanel
    private let label = NSTextField(labelWithString: "")
    private let spinner = NSProgressIndicator()
    private var hideTimer: Timer?
    /// Bumped on every show, so a fade that started before a newer line doesn't hide it.
    private var generation = 0
    /// From the first show until the fade-out ends.
    private(set) var isShown = false

    init() {
        panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 200, height: 40),
                        styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
        panel.level = .floating
        panel.isFloatingPanel = true
        panel.hidesOnDeactivate = false
        panel.backgroundColor = .clear
        panel.isOpaque = false
        panel.hasShadow = true
        panel.ignoresMouseEvents = true
        panel.collectionBehavior = [.canJoinAllSpaces, .transient, .ignoresCycle]
        let background = NSVisualEffectView()
        background.material = .hudWindow
        background.blendingMode = .behindWindow
        background.state = .active
        background.wantsLayer = true
        background.layer?.cornerRadius = 10
        background.layer?.masksToBounds = true
        spinner.style = .spinning
        spinner.controlSize = .small
        spinner.isDisplayedWhenStopped = false
        label.font = .systemFont(ofSize: NSFont.systemFontSize, weight: .medium)
        label.lineBreakMode = .byTruncatingTail
        let row = NSStackView(views: [spinner, label])
        row.orientation = .horizontal
        row.spacing = 8
        row.edgeInsets = NSEdgeInsets(top: 10, left: 14, bottom: 10, right: 16)
        row.translatesAutoresizingMaskIntoConstraints = false
        background.addSubview(row)
        NSLayoutConstraint.activate([
            row.leadingAnchor.constraint(equalTo: background.leadingAnchor),
            row.trailingAnchor.constraint(equalTo: background.trailingAnchor),
            row.topAnchor.constraint(equalTo: background.topAnchor),
            row.bottomAnchor.constraint(equalTo: background.bottomAnchor),
            label.widthAnchor.constraint(lessThanOrEqualToConstant: 420)
        ])
        panel.contentView = background
    }

    /// Shows or updates the toast. A line that is no longer working stays four seconds, then fades out.
    func show(_ text: String, working: Bool, over window: NSWindow?) {
        hideTimer?.invalidate()
        hideTimer = nil
        generation += 1
        label.stringValue = text
        // A hidden view leaves the stack, so a finished line has no gap where the spinner was.
        spinner.isHidden = !working
        if working { spinner.startAnimation(nil) } else { spinner.stopAnimation(nil) }
        panel.setContentSize(panel.contentView!.fittingSize)
        place(over: window)
        if !isShown {
            isShown = true
            panel.alphaValue = 0
            panel.orderFrontRegardless()
        }
        NSAnimationContext.runAnimationGroup { $0.duration = 0.15; panel.animator().alphaValue = 1 }
        NSAccessibility.post(element: NSApp as Any, notification: .announcementRequested,
                             userInfo: [.announcement: text, .priority: NSAccessibilityPriorityLevel.high.rawValue])
        if !working {
            hideTimer = Timer.scheduledTimer(withTimeInterval: 4, repeats: false) { [weak self] _ in
                Task { @MainActor in self?.hide() }
            }
        }
    }

    private func hide() {
        hideTimer = nil
        let fading = generation
        NSAnimationContext.runAnimationGroup({ $0.duration = 0.3; panel.animator().alphaValue = 0 }) { [weak self] in
            Task { @MainActor in
                guard let self = self, self.generation == fading else { return }
                self.panel.orderOut(nil)
                self.isShown = false
            }
        }
    }

    /// Top centre of a visible dashboard window, otherwise the top right of the screen under the menu bar.
    private func place(over window: NSWindow?) {
        let size = panel.frame.size
        let origin: NSPoint
        if let window = window, window.isVisible, !window.isMiniaturized {
            let frame = window.frame
            origin = NSPoint(x: frame.midX - size.width / 2, y: frame.maxY - 44 - size.height)
        } else {
            let area = (NSScreen.main ?? NSScreen.screens[0]).visibleFrame
            origin = NSPoint(x: area.maxX - size.width - 16, y: area.maxY - size.height - 12)
        }
        panel.setFrameOrigin(origin)
    }
}
