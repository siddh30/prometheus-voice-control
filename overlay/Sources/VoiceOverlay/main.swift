import AppKit
import SwiftUI
import Combine
import Combine

/// Borderless, non-activating panel so the overlay never steals focus from the app you are typing into.
/// The widget never becomes the active window (it must not steal typing from your app), so without this the first click
/// on it after using another app (e.g. right after a dictation was typed there) only "focuses" it and the button under
/// the pointer does nothing. Accept that first click as a real click. (Dragging by the background still moves it.)
final class ClickThroughHostingView<Content: View>: NSHostingView<Content> {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

final class OverlayPanel: NSPanel {
    /// Never key (so it can't steal typing from the app you're in), except while you are typing a message to Prometheus.
    var allowKey = false
    override var canBecomeKey: Bool { allowKey }
    override var canBecomeMain: Bool { false }

    /// An app without a menu bar has no Edit menu, so cmd+V/C/X/A do nothing in its text fields. Route them ourselves.
    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        guard event.type == .keyDown, event.modifierFlags.intersection([.command, .option, .control]) == .command,
              let key = event.charactersIgnoringModifiers?.lowercased() else { return super.performKeyEquivalent(with: event) }
        let action: Selector?
        switch key {
        case "v": action = #selector(NSText.paste(_:))
        case "c": action = #selector(NSText.copy(_:))
        case "x": action = #selector(NSText.cut(_:))
        case "a": action = #selector(NSText.selectAll(_:))
        case "z": action = Selector(("undo:"))
        default: action = nil
        }
        if let action, NSApp.sendAction(action, to: nil, from: self) { return true }
        return super.performKeyEquivalent(with: event)
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    var panel: OverlayPanel!
    var socket: DaemonSocket!
    let model = OverlayModel()
    var approvalWatch: AnyCancellable?
    var supervisor: DaemonSupervisor?
    let hotkeys = HotkeyTap()
    var badgeWatch: AnyCancellable?
    var typingWatch: AnyCancellable?
    var bag = Set<AnyCancellable>()
    let notes = NoteWindows()

    func applicationDidFinishLaunching(_ n: Notification) {
        supervisor = DaemonSupervisor()
        supervisor?.start()
        let host = ProcessInfo.processInfo.environment["VOICECTL_WS"] ?? "ws://127.0.0.1:8765"
        socket = DaemonSocket(url: URL(string: host)!, model: model)
        hotkeys.send = { [weak self] msg in self?.socket.send(msg) }
        hotkeys.isRecording = { MainActor.assumeIsolated { [weak self] in
            guard let m = self?.model else { return false }
            // Esc is ours while recording, and for the whole span of a hands-free conversation
            if m.conversational { return m.phase != .idle && m.phase != .done }
            return m.phase == .listening
        } }
        hotkeys.onTrust = { [weak self] ok in MainActor.assumeIsolated { self?.model.needsPermission = !ok } }
        socket.onConfig = { [weak self] keys, cancel in self?.hotkeys.configure(hotkeys: keys, cancel: cancel) }
        hotkeys.start()
        // Dock icon badge: you can see "REC" even when the widget is hidden behind a full-screen app.
        badgeWatch = model.$phase.receive(on: RunLoop.main).sink { phase in
            switch phase {
            case .listening: NSApp.dockTile.badgeLabel = "REC"
            case .transcribing, .handling, .thinking, .acting: NSApp.dockTile.badgeLabel = "…"
            case .awaiting_approval: NSApp.dockTile.badgeLabel = "?"
            default: NSApp.dockTile.badgeLabel = nil
            }
        }

        let hosting = ClickThroughHostingView(rootView: OverlayView(model: model, onSize: { [weak self] size in
            DispatchQueue.main.async { self?.place(size: size) }
        }, onCardHeight: { [weak self] h in
            DispatchQueue.main.async { self?.cardHeight = h; self?.publishCard() }
        }))
        panel = OverlayPanel(contentRect: NSRect(x: 0, y: 0, width: 200, height: 80),
                             styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.contentView = hosting
        model.pickDocuments = { [weak self] in self?.addDocumentMenu() }      // the paperclip in the pill
        typingWatch = Publishers.CombineLatest(model.$typing, model.$rateOpen).map { $0 || $1 }.removeDuplicates().sink { [weak self] on in
            guard let self = self else { return }          // the type box and the thumbs-down note box both need the keyboard
            self.panel.allowKey = on
            if on { self.panel.makeKey() } else { self.panel.resignKey() }
        }
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.level = .statusBar                       // floats above normal windows, incl. full-screen apps
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        panel.isMovableByWindowBackground = true       // drag it anywhere
        loadAnchor()
        place(size: CGSize(width: OverlayView.windowWidth, height: OverlayView.windowHeight))   // the OverlayView's fixed frame
        panel.orderFrontRegardless()
        model.$note.compactMap { $0 }.receive(on: RunLoop.main).sink { [weak self] n in self?.notes.show(n) }.store(in: &bag)

        NotificationCenter.default.addObserver(self, selector: #selector(screensChanged),
                                               name: NSApplication.didChangeScreenParametersNotification, object: nil)
        NotificationCenter.default.addObserver(self, selector: #selector(userMoved),
                                               name: NSWindow.didMoveNotification, object: panel)
        DistributedNotificationCenter.default().addObserver(self, selector: #selector(publishCard),
                                                            name: Self.cardAsked, object: nil)
    }

    // Where the card is, for other apps (a widget that wants to sit next to it): "bundle id|centre x|top y" in screen
    // points, posted when the card changes size or moves and when asked; "bundle id|gone" when the app quits.
    static let cardMoved = Notification.Name("com.siddharth.prometheus.card")
    static let cardAsked = Notification.Name("com.siddharth.prometheus.cardAsked")
    var cardHeight: CGFloat = 0

    @objc func publishCard() {
        guard let panel, cardHeight > 0 else { return }
        let f = panel.frame                                          // the card sits at the bottom of the window
        let top = f.minY + min(cardHeight, OverlayView.windowHeight)
        let id = Bundle.main.bundleIdentifier ?? "VoiceOverlay"
        DistributedNotificationCenter.default().postNotificationName(Self.cardMoved, object: "\(id)|\(f.midX)|\(top)",
                                                                     userInfo: nil, deliverImmediately: true)
    }

    // The window always hugs the widget. Position is stored as an anchor (center-x + the edge that stays
    // put), so the widget grows downward when it sits in the top half of the screen and upward otherwise.
    var anchorX: CGFloat = 0, anchorY: CGFloat = 0, growsDown = false
    var placing = false

    func defaultAnchor() {
        guard let vf = NSScreen.main?.visibleFrame else { return }
        anchorX = vf.midX; anchorY = vf.minY + 12; growsDown = false
    }

    func loadAnchor() {
        let d = UserDefaults.standard
        if d.object(forKey: "anchorX") != nil {
            anchorX = d.double(forKey: "anchorX"); anchorY = d.double(forKey: "anchorY"); growsDown = d.bool(forKey: "growsDown")
        } else { defaultAnchor() }
    }

    func place(size: CGSize) {
        guard size.width > 1, size.height > 1 else { return }
        let screen = NSScreen.screens.first { $0.frame.contains(NSPoint(x: anchorX, y: anchorY)) } ?? NSScreen.main
        guard let vf = screen?.visibleFrame else { return }
        var x = anchorX - size.width / 2
        var y = growsDown ? anchorY - size.height : anchorY
        x = min(max(x, vf.minX), vf.maxX - size.width)
        y = max(min(y, vf.maxY - size.height), vf.minY)   // on a short screen keep the bottom (where the widget sits) visible
        placing = true
        panel.setFrame(NSRect(x: x, y: y, width: size.width, height: size.height), display: true)
        placing = false
    }

    @objc func userMoved() {
        publishCard()                                    // dragged or placed: tell other apps where the card went
        guard !placing, let vf = panel.screen?.visibleFrame else { return }
        let f = panel.frame
        growsDown = f.midY > vf.midY
        anchorX = f.midX
        anchorY = growsDown ? f.maxY : f.minY
        let d = UserDefaults.standard
        d.set(anchorX, forKey: "anchorX"); d.set(anchorY, forKey: "anchorY"); d.set(growsDown, forKey: "growsDown")
    }

    func resetPosition() {
        UserDefaults.standard.removeObject(forKey: "anchorX")
        defaultAnchor()
        place(size: panel.frame.size)
    }

    @objc func screensChanged() { place(size: panel.frame.size) }

    func applicationWillTerminate(_ n: Notification) {
        supervisor?.stop()
        DistributedNotificationCenter.default().postNotificationName(Self.cardMoved, object: "\(Bundle.main.bundleIdentifier ?? "VoiceOverlay")|gone",
                                                                     userInfo: nil, deliverImmediately: true)
    }

    // Right-click the Dock icon for these.
    func applicationDockMenu(_ sender: NSApplication) -> NSMenu? {
        let m = NSMenu()
        m.addItem(withTitle: "Add a document… (resume, notes, any file)", action: #selector(addDocumentMenu), keyEquivalent: "").target = self
        m.addItem(withTitle: "Open Phoenix traces", action: #selector(openPhoenix), keyEquivalent: "").target = self
        m.addItem(withTitle: "Restart voice daemon", action: #selector(restartDaemon), keyEquivalent: "").target = self
        m.addItem(withTitle: model.voiceOn ? "Voice replies: on (click for text only)" : "Text only (click to hear replies)", action: #selector(toggleVoiceMenu), keyEquivalent: "").target = self
        m.addItem(withTitle: model.citrixMode ? "Citrix mode: on (typing key by key; click to paste)" : "Citrix mode: off (click to type key by key)", action: #selector(toggleCitrixMenu), keyEquivalent: "").target = self
        m.addItem(withTitle: "New conversation (clean context)", action: #selector(newChatMenu), keyEquivalent: "").target = self
        m.addItem(withTitle: "Start fresh (forget everything)", action: #selector(startFreshMenu), keyEquivalent: "").target = self
        m.addItem(withTitle: "Clean memory now", action: #selector(cleanMemory), keyEquivalent: "").target = self
        m.addItem(withTitle: "Refresh the widget", action: #selector(refreshMenu), keyEquivalent: "").target = self
        m.addItem(withTitle: "Reset widget position", action: #selector(resetPos), keyEquivalent: "").target = self
        return m
    }
    /// Files for Prometheus to read and keep (daemon: core/documents.py). Three ways in: this Dock menu item, dropping
    /// files on the Dock icon, or dropping them on the widget's card.
    private var documentPicker: NSOpenPanel?
    @objc func addDocumentMenu() {
        // Never runModal here: the widget floats above normal windows, so a modal picker opened from it could land behind
        // the app you were using, and an app-modal panel blocks every click on the widget until it is answered.
        // A picker we lost track of (closed without its completion running, or hidden) must not block every later click.
        if let open = documentPicker {
            if open.isVisible { open.orderFrontRegardless(); return }
            documentPicker = nil
        }
        // While Prometheus waits for your answer the type box is open and the widget is the key window. Give the keyboard
        // back first, or the picker has to take focus from a window that is holding it and never appears.
        if model.typing { model.typing = false }      // the typingWatch sink resigns key for us
        let panel = NSOpenPanel()
        panel.title = "Give Prometheus a document"
        panel.message = "A resume, notes, a PDF, a photo of a page, a spreadsheet: Prometheus reads it on this Mac and uses it from now on."
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        panel.level = NSWindow.Level(rawValue: NSWindow.Level.statusBar.rawValue + 1)   // above the widget
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]            // show on the Space you are looking at
        documentPicker = panel
        NSApp.activate(ignoringOtherApps: true)
        panel.center()
        panel.begin { [weak self] response in
            self?.documentPicker = nil
            if response == .OK { self?.addDocuments(panel.urls) }
        }
        panel.makeKeyAndOrderFront(nil)
    }
    func application(_ application: NSApplication, open urls: [URL]) { addDocuments(urls) }      // dropped on the Dock icon
    func addDocuments(_ urls: [URL]) {
        for u in urls where u.isFileURL { model.send(.document(path: u.path)) }
    }
    @objc func openPhoenix() { NSWorkspace.shared.open(URL(string: "http://localhost:6006")!) }
    @objc func toggleVoiceMenu() { model.toggleVoice() }
    @objc func toggleCitrixMenu() { model.toggleCitrix() }
    @objc func newChatMenu() { model.newConversation() }
    @objc func startFreshMenu() { model.startFresh() }
    @objc func refreshMenu() { model.refresh() }
    @objc func cleanMemory() { if let j = Command.maintenance.json { socket.send(j) } }
    @objc func resetPos() { resetPosition() }
    @objc func restartDaemon() { supervisor?.restartDaemon() }
    func applicationShouldTerminateAfterLastWindowClosed(_ s: NSApplication) -> Bool { false }


    /// Bottom-center of the main screen, above the Dock.
    func position() {
        guard let screen = NSScreen.main else { return }
        let f = screen.visibleFrame
        panel.setFrame(NSRect(x: f.midX - OverlayView.windowWidth / 2, y: f.minY + 12, width: OverlayView.windowWidth, height: OverlayView.windowHeight), display: true)
    }
}

MainActor.assumeIsolated {
    if let i = CommandLine.arguments.firstIndex(of: "--icon"), i + 1 < CommandLine.arguments.count {
        _ = NSApplication.shared
        renderIcon(to: CommandLine.arguments[i + 1])
        exit(0)
    }
    if let i = CommandLine.arguments.firstIndex(of: "--snapshot"), i + 1 < CommandLine.arguments.count {
        _ = NSApplication.shared
        renderSnapshots(to: CommandLine.arguments[i + 1])
        exit(0)
    }
    let app = NSApplication.shared
    // Inside the .app: normal Dock icon. From the command line: stay invisible (dev mode).
    app.setActivationPolicy(Bundle.main.bundlePath.hasSuffix(".app") ? .regular : .accessory)
    let delegate = AppDelegate()
    app.delegate = delegate
    app.run()
}
