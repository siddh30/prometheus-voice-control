import AppKit
import SwiftUI

/// A long or list-shaped answer from Prometheus (job matches, a recipe, a summary), shown as a sticky note that stays
/// on screen until you close it. The daemon sends it as a `note` event {title, markdown}.
struct NoteData: Identifiable, Equatable {
    let id = UUID()
    /// The daemon's id for this note. The same id means "an update to that note" (it is changed in place); a different
    /// id, or none, is a new note that opens beside the old one.
    var noteId = ""
    var title: String
    var markdown: String
    var date = Date()
}

// MARK: - Markdown, the small subset answers use

enum MDBlock: Equatable {
    case heading(level: Int, text: String)
    case bullet(text: String, indent: Int)
    case numbered(number: String, text: String, indent: Int)
    case paragraph(String)
    case table(String)
    case rule
}

/// Line-based parser: headings, bullet and numbered lists (with indentation), tables kept as rows, paragraphs.
/// Inline formatting (bold, italics, code, links) is left in the text for `inline()`.
func parseMarkdown(_ md: String) -> [MDBlock] {
    var blocks: [MDBlock] = []
    var para: [String] = []
    func flush() {
        if !para.isEmpty { blocks.append(.paragraph(para.joined(separator: " "))); para = [] }
    }
    for raw in md.replacingOccurrences(of: "\r", with: "").components(separatedBy: "\n") {
        let indent = raw.prefix { $0 == " " || $0 == "\t" }.count / 2
        let line = raw.trimmingCharacters(in: .whitespaces)
        if line.isEmpty { flush(); continue }
        if line.range(of: #"^(-{3,}|\*{3,}|_{3,})$"#, options: .regularExpression) != nil { flush(); blocks.append(.rule); continue }
        if let m = line.range(of: #"^#{1,6}\s+"#, options: .regularExpression) {
            flush()
            let level = line[m].filter { $0 == "#" }.count
            blocks.append(.heading(level: level, text: String(line[m.upperBound...]).trimmingCharacters(in: CharacterSet(charactersIn: " #"))))
            continue
        }
        if let m = line.range(of: #"^[-*+]\s+"#, options: .regularExpression) {
            flush(); blocks.append(.bullet(text: String(line[m.upperBound...]), indent: indent)); continue
        }
        if let m = line.range(of: #"^\d{1,3}[.)]\s+"#, options: .regularExpression) {
            flush()
            let number = line[m].trimmingCharacters(in: CharacterSet(charactersIn: " )."))
            blocks.append(.numbered(number: number, text: String(line[m.upperBound...]), indent: indent)); continue
        }
        if line.hasPrefix("|") {
            flush()
            if line.range(of: #"^\|[\s:|-]+\|?$"#, options: .regularExpression) != nil { continue }   // the |---| separator row
            let cells = line.split(separator: "|").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
            blocks.append(.table(cells.joined(separator: "  ·  "))); continue
        }
        para.append(line)
    }
    flush()
    return blocks
}

/// Bold, italics, `code` and [links](url) inside one block; falls back to the plain text if it isn't valid Markdown.
func inline(_ text: String) -> AttributedString {
    let opts = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
    guard var s = try? AttributedString(markdown: text, options: opts) else { return AttributedString(text) }
    for run in s.runs where run.link != nil {
        s[run.range].foregroundColor = Color(red: 0.10, green: 0.33, blue: 0.75)
        s[run.range].underlineStyle = .single
    }
    return s
}

struct MarkdownView: View {
    let blocks: [MDBlock]
    let ink = Color(red: 0.16, green: 0.14, blue: 0.08)

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
                switch block {
                case .heading(let level, let text):
                    Text(inline(text)).font(.system(size: level <= 1 ? 15 : level == 2 ? 13.5 : 12.5, weight: .bold, design: .rounded))
                        .padding(.top, 4)
                case .bullet(let text, let indent):
                    row(marker: "•", text: text, indent: indent)
                case .numbered(let number, let text, let indent):
                    row(marker: "\(number).", text: text, indent: indent)
                case .paragraph(let text):
                    Text(inline(text)).font(.system(size: 12.5, design: .rounded))
                case .table(let text):
                    Text(inline(text)).font(.system(size: 11.5, design: .monospaced))
                case .rule:
                    Rectangle().fill(ink.opacity(0.15)).frame(height: 1).padding(.vertical, 2)
                }
            }
        }
        .foregroundStyle(ink)
        .textSelection(.enabled)
        .fixedSize(horizontal: false, vertical: true)
    }

    private func row(marker: String, text: String, indent: Int) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            Text(marker).font(.system(size: 12.5, weight: .semibold, design: .rounded)).frame(minWidth: 14, alignment: .trailing)
            Text(inline(text)).font(.system(size: 12.5, design: .rounded))
        }
        .padding(.leading, CGFloat(indent) * 14)
    }
}

// MARK: - The note

@MainActor
final class NoteState: ObservableObject {
    @Published var note: NoteData
    @Published var pinned = false
    @Published var status = ""
    var onClose: () -> Void = {}
    var onPin: (Bool) -> Void = { _ in }

    init(_ note: NoteData) { self.note = note }

    var fullText: String { note.title.isEmpty ? note.markdown : "# \(note.title)\n\n\(note.markdown)" }

    func copy() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(fullText, forType: .string)
        flash("Copied")
    }

    /// Saves the note as Markdown in ~/Documents/Prometheus and says where.
    func save() {
        let dir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Documents/Prometheus", isDirectory: true)
        let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd HH.mm"
        let name = note.title.isEmpty ? "Note" : note.title
        let safe = String(name.map { "/:\\?*\"<>|".contains($0) ? "-" : $0 }.prefix(60)).trimmingCharacters(in: .whitespaces)
        let url = dir.appendingPathComponent("\(f.string(from: note.date)) \(safe).md")
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try fullText.write(to: url, atomically: true, encoding: .utf8)
            savedURL = url
            flash("Saved to Documents/Prometheus")
        } catch {
            flash("Couldn't save: \(error.localizedDescription)")
        }
    }
    var savedURL: URL?

    func togglePin() { pinned.toggle(); onPin(pinned) }

    private func flash(_ text: String) {
        status = text
        Task { try? await Task.sleep(nanoseconds: 2_500_000_000); if status == text { status = "" } }
    }
}

struct NoteView: View {
    @ObservedObject var state: NoteState
    static let paper = Color(red: 1.0, green: 0.95, blue: 0.66)
    static let ink = Color(red: 0.16, green: 0.14, blue: 0.08)

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            Rectangle().fill(Self.ink.opacity(0.12)).frame(height: 1)
            if snapshotFlat {                          // ImageRenderer cannot draw inside a ScrollView
                content
                Spacer(minLength: 0)
            } else {
                ScrollView { content }
            }
            if !state.status.isEmpty {
                Text(state.status).font(.system(size: 10.5, weight: .medium, design: .rounded))
                    .foregroundStyle(Self.ink.opacity(0.6))
                    .padding(.horizontal, 14).padding(.bottom, 8)
                    .onTapGesture { if let u = state.savedURL { NSWorkspace.shared.activateFileViewerSelecting([u]) } }
            }
        }
        .background(Self.paper)
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(Self.ink.opacity(0.10), lineWidth: 1))
    }

    private var content: some View {
        MarkdownView(blocks: parseMarkdown(state.note.markdown))
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(14)
    }

    private var header: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 1) {
                Text(state.note.title.isEmpty ? "Prometheus" : state.note.title)
                    .font(.system(size: 12.5, weight: .semibold, design: .rounded)).lineLimit(1).truncationMode(.tail)
                Text(state.note.date.formatted(date: .omitted, time: .shortened))
                    .font(.system(size: 9.5, weight: .medium, design: .rounded)).opacity(0.55)
            }
            Spacer(minLength: 4)
            icon(state.pinned ? "pin.fill" : "pin", state.pinned ? "Pinned: stays when the next note arrives" : "Pin: keep this note when the next one arrives") { state.togglePin() }
            icon("doc.on.doc", "Copy as Markdown") { state.copy() }
            icon("square.and.arrow.down", "Save to Documents/Prometheus") { state.save() }
            icon("xmark", "Close") { state.onClose() }
        }
        .foregroundStyle(Self.ink)
        .padding(.horizontal, 14).padding(.vertical, 10)
    }

    private func icon(_ name: String, _ help: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: name).font(.system(size: 11.5, weight: .semibold)).frame(width: 22, height: 22).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(help)
    }
}

// MARK: - Windows

/// A floating panel that does not take focus from the app you are in, but can become key when clicked
/// (so you can select and copy text in it).
final class NotePanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

/// Notes on screen. A note with the id of one already open updates that note in place; any other note opens a new window
/// and the older ones stay (the previous live note is kept as if pinned) until you close them. At most `maxOpen` stay.
@MainActor
final class NoteWindows {
    private var current: (panel: NotePanel, state: NoteState)?
    private var pinned: [NotePanel] = []
    private var states: [ObjectIdentifier: NoteState] = [:]
    private var order: [NotePanel] = []          // oldest first, every open note
    static let size = NSSize(width: 400, height: 480)
    static let maxOpen = 5

    func show(_ note: NoteData) {
        // 1. the same task again: update that note where it is
        if !note.noteId.isEmpty,
           let panel = order.first(where: { states[ObjectIdentifier($0)]?.note.noteId == note.noteId }),
           let state = states[ObjectIdentifier(panel)] {
            state.note = note
            state.status = ""
            panel.orderFrontRegardless()
            return
        }
        // 2. a different task: the live note stays on screen; the new one opens beside it
        if let cur = current {
            cur.state.pinned = true
            pinned.append(cur.panel)
            current = nil
        }
        while order.count >= Self.maxOpen, let oldest = order.first {
            if let st = states[ObjectIdentifier(oldest)] { st.onClose() } else { order.removeFirst() }
        }
        let state = NoteState(note)
        let panel = NotePanel(contentRect: NSRect(origin: .zero, size: Self.size),
                              styleMask: [.borderless, .nonactivatingPanel, .resizable], backing: .buffered, defer: false)
        panel.contentView = NSHostingView(rootView: NoteView(state: state))
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.isMovableByWindowBackground = true
        panel.minSize = NSSize(width: 280, height: 200)
        panel.setFrame(frameForNew(), display: false)
        states[ObjectIdentifier(panel)] = state
        order.append(panel)
        state.onClose = { [weak self, weak panel] in
            guard let self, let panel else { return }
            self.remember(panel)
            panel.orderOut(nil)
            self.states[ObjectIdentifier(panel)] = nil
            self.order.removeAll { $0 === panel }
            if self.current?.panel === panel { self.current = nil }
            self.pinned.removeAll { $0 === panel }
        }
        state.onPin = { [weak self, weak panel] on in
            guard let self, let panel else { return }
            if on, self.current?.panel === panel { self.current = nil; self.pinned.append(panel) }
            else if !on, self.current == nil { self.pinned.removeAll { $0 === panel }; self.current = (panel, state) }
        }
        current = (panel, state)
        panel.orderFrontRegardless()
    }

    /// Where the last live note was (you moved or resized it), else the top-right of the screen; pinned notes are
    /// stacked so a new note never lands exactly on top of one.
    private func frameForNew() -> NSRect {
        let vf = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        var frame: NSRect
        if let saved = UserDefaults.standard.string(forKey: "noteFrame") {
            frame = NSRectFromString(saved)
        } else {
            frame = NSRect(x: vf.maxX - Self.size.width - 24, y: vf.maxY - Self.size.height - 24, width: Self.size.width, height: Self.size.height)
        }
        while pinned.contains(where: { abs($0.frame.minX - frame.minX) < 8 && abs($0.frame.maxY - frame.maxY) < 8 }) {
            frame = frame.offsetBy(dx: -28, dy: -28)
        }
        if !vf.intersects(frame) { frame.origin = NSPoint(x: vf.maxX - frame.width - 24, y: vf.maxY - frame.height - 24) }
        return frame
    }

    private func remember(_ panel: NSPanel) {
        UserDefaults.standard.set(NSStringFromRect(panel.frame), forKey: "noteFrame")
    }
}
