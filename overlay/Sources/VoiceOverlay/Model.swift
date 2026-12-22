import AppKit
import SwiftUI

enum Phase: String {
    case idle, listening, transcribing, handling, typing, thinking, acting, awaiting_approval, error, done, music

    var label: String {
        switch self {
        case .idle: return "IDLE"
        case .listening: return "LISTENING"
        case .transcribing: return "TRANSCRIBING"
        case .handling, .thinking: return "THINKING"
        case .typing: return "TYPING"
        case .acting: return "WORKING"
        case .awaiting_approval: return "APPROVE?"
        case .error: return "ERROR"
        case .done: return "DONE"
        case .music: return "PLAYING"
        }
    }
}

struct Palette {
    let a: Color, b: Color, c: Color
    static let idle = Palette(a: .white.opacity(0.55), b: .gray.opacity(0.5), c: .white.opacity(0.35))
    static let listening = Palette(a: Color(red: 1.0, green: 0.30, blue: 0.40), b: Color(red: 1.0, green: 0.55, blue: 0.35), c: Color(red: 0.95, green: 0.25, blue: 0.65))
    static let transcribing = Palette(a: Color(red: 1.0, green: 0.78, blue: 0.30), b: Color(red: 1.0, green: 0.62, blue: 0.20), c: Color(red: 1.0, green: 0.90, blue: 0.55))
    static let agent = Palette(a: Color(red: 0.55, green: 0.40, blue: 1.0), b: Color(red: 0.35, green: 0.55, blue: 1.0), c: Color(red: 0.80, green: 0.45, blue: 1.0))
    static let action = Palette(a: Color(red: 0.20, green: 0.80, blue: 0.95), b: Color(red: 0.25, green: 0.95, blue: 0.70), c: Color(red: 0.35, green: 0.60, blue: 1.0))
    static let result = Palette(a: Color(red: 0.74, green: 0.45, blue: 1.0), b: Color(red: 0.95, green: 0.50, blue: 0.90), c: Color(red: 0.58, green: 0.52, blue: 1.0))
    static let convo = Palette(a: Color(red: 0.25, green: 0.85, blue: 0.80), b: Color(red: 0.35, green: 0.70, blue: 1.0), c: Color(red: 0.45, green: 0.95, blue: 0.65))
    static let done = Palette(a: Color(red: 0.30, green: 0.90, blue: 0.55), b: Color(red: 0.40, green: 0.95, blue: 0.75), c: Color(red: 0.55, green: 1.0, blue: 0.60))
    static let error = Palette(a: Color(red: 1.0, green: 0.25, blue: 0.25), b: Color(red: 1.0, green: 0.45, blue: 0.30), c: Color(red: 0.8, green: 0.15, blue: 0.25))
}

struct ChecklistItem: Identifiable {
    let id = UUID()
    var text: String
    var status: String          // pending | in_progress | done | skipped | failed
}

struct Step: Identifiable {
    let id = UUID()
    var text: String
    var done: Bool
    var failed = false
}

@MainActor
final class OverlayModel: ObservableObject {
    @Published var phase: Phase = .idle
    @Published var mode: String? = nil
    @Published var level: Double = 0          // smoothed 0...1
    @Published var transcript: String = ""
    @Published var notice: String = ""
    @Published var plan: [String] = []
    @Published var steps: [Step] = []
    @Published var result: String = ""
    @Published var note: NoteData? = nil      // a long / list-shaped answer: shown as a sticky note window
    @Published var connected = false { didSet { if connected && !oldValue { sendInputMode() } } }     // a restarted daemon is told the mode again
    @Published var stalled = false            // connected, but the daemon has said nothing for a while
    @Published var flash: Palette? = nil      // brief "done" / error tint
    @Published var approval: String? = nil
    @Published var session: String? = nil     // agent session chip
    @Published var listenStart: Date? = nil
    @Published var speaking = false
    @Published var checklist: [ChecklistItem] = []
    @Published var typing = false { didSet { if typing != oldValue { sendInputMode() } } }   // the type box is open = typing mode: voice is ignored
    @Published var voiceOn = true             // speak replies aloud, or show them as text only (e.g. on speakers)
    @Published var citrixMode = Paster.citrixMode   // dictation is typed key by key (no clipboard paste), for Citrix Viewer and other remote windows
    @Published var musicTitle = ""
    @Published var jobActive = false          // the agent is working in the background while we keep talking
    @Published var jobText = ""
    @Published var route: String? = nil       // assistant decision: action | agent | chat
    @Published var rating: String? = nil      // your thumbs on the run on screen: up | down
    @Published var rateOpen = false           // thumbs down: the note box is open
    @Published var ratingSaved: Bool? = nil   // the daemon's answer: saved or not
    @Published var needsPermission = false     // hotkeys can't be captured yet

    private var clearTask: Task<Void, Never>?
    var send: ((String) -> Void)?
    var reconnect: (() -> Void)?
    func send(_ command: Command) { if let json = command.json { send?(json) } }

    /// The hands-free conversation modes (they keep listening, show replies, can be talked over).
    var conversational: Bool { mode == "assistant" || mode == "conversation" || mode == "prometheus" }

    /// What the pill says. After a run finishes it names the outcome instead of dropping straight to IDLE.
    var label: String {
        if !connected { return "CONNECTING" }
        if stalled { return "NOT RESPONDING" }
        if typing && phase == .listening && !speaking { return jobActive ? "WORKING" : "READY" }    // typing mode: nothing is being listened to
        if speaking && phase != .listening && phase != .transcribing { return "SPEAKING" }
        if jobActive && (phase == .listening || phase == .transcribing) { return "WORKING" }   // never "thinking" while talking
        if phase == .idle { return isActive ? "IDLE" : "PROMETHEUS" }   // resting pill carries the name; once the card is open the tag already says it
        guard phase == .done else { return phase.label }
        if awaitingReply { return "YOUR TURN" }      // Prometheus asked you something: it's waiting, not ended
        switch mode {
        case "dictate": return "TYPED"
        case "agent": return "RESULT"
        case "assistant", "conversation", "prometheus": return "ENDED"
        default: return "DONE"
        }
    }

    /// A finished run you can rate: something was asked, something came back, and nothing is still going on.
    /// The agent's answer is a question to you ("Any dream companies?"): the run is waiting for your reply.
    var awaitingReply: Bool {
        conversational && (phase == .done || phase == .idle) && !speaking && OverlayModel.asksSomething(result)
    }

    /// A question in the last three sentences ("…your career? … Or say 'go ahead'.") means it's your turn.
    static func asksSomething(_ text: String) -> Bool {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard t.contains("?") else { return false }
        var sentences: [String] = []
        var cur = ""
        for ch in t {
            cur.append(ch)
            if ".?!".contains(ch) { sentences.append(cur.trimmingCharacters(in: .whitespaces)); cur = "" }
        }
        if !cur.trimmingCharacters(in: .whitespaces).isEmpty { sentences.append(cur) }
        return sentences.suffix(3).contains { $0.trimmingCharacters(in: .whitespacesAndNewlines).hasSuffix("?") }
    }

    var canRate: Bool {
        guard !awaitingReply else { return false }    // nothing to rate yet: it asked you something
        guard mode == "agent" || conversational, !transcript.isEmpty, approval == nil, !speaking, !jobActive,
              phase == .idle || phase == .done else { return false }
        return !result.isEmpty || !checklist.isEmpty || !steps.isEmpty
    }

    /// Thumbs up is sent at once. Thumbs down opens a note box first ("what went wrong?"), which can be skipped.
    func rate(_ value: String) {
        guard rating == nil || rateOpen else { return }
        rating = value
        if value == "down" { rateOpen = true; return }
        send(.feedback(rating: value, note: ""))
    }

    func sendNote(_ note: String) {
        rateOpen = false
        send(.feedback(rating: rating ?? "down", note: note))
    }

    var isActive: Bool { typing || phase == .music || needsPermission || speaking || jobActive || !checklist.isEmpty || phase != .idle || !transcript.isEmpty || !notice.isEmpty || !steps.isEmpty || !result.isEmpty }
    var expanded: Bool {
        let panelContent = !plan.isEmpty || !steps.isEmpty || !result.isEmpty || approval != nil
        return (mode == "agent" || conversational) && (panelContent || !checklist.isEmpty)
    }

    /// Typing and talking are two separate input kinds. Anything about the microphone (waveform, level, "listening")
    /// belongs only to the voice kind; while the type box is open the daemon ignores the microphone entirely.
    var usesMic: Bool { !typing }

    /// The result line, unless it only restates the checklist or steps already on screen ("Opened linkedin.com" twice).
    /// The checklist is the progress report, not an answer: a result shows only when it adds something to it.
    var visibleResult: String {
        let words = { (t: String) -> Set<String> in
            Set(t.lowercased().split(whereSeparator: { !$0.isLetter && !$0.isNumber }).map(String.init))
        }
        let r = words(result)
        if r.isEmpty { return "" }
        let shown = checklist.map(\.text) + steps.map(\.text)
        if shown.isEmpty { return result }
        let known = shown.reduce(into: Set<String>()) { $0.formUnion(words($1)) }
        let fresh = r.subtracting(known).subtracting(["the", "a", "an", "i", "i've", "ive", "it", "is", "to", "and", "done", "ok", "okay", "https", "http", "www", "com"])
        return fresh.count * 5 <= r.count ? "" : result       // at most a fifth of its words are new: it is the same report again
    }

    /// Chip text: what the assistant decided to do with your request, else the mode.
    var tag: String { (route.map { $0 == "chat" ? "CHAT" : $0.uppercased() } ?? mode ?? "").uppercased() }

    /// One colour per state, the same in every mode:
    /// red = recording your dictation (F9) · turquoise = listening to you in agent mode (Ctrl+F10), or waiting for your reply
    /// yellow = transcribing / thinking · purple = working through a checklist in the browser or on the Mac
    /// green = done (typed, answered).
    var palette: Palette {
        if let f = flash { return f }
        switch phase {
        case .idle: return .idle
        case .listening: return mode == "dictate" ? .listening : .convo
        case .transcribing, .handling, .thinking: return .transcribing
        case .acting, .awaiting_approval: return .agent
        case .typing: return .done
        case .done: return awaitingReply ? .convo : .done
        case .music: return .convo
        case .error: return .error
        }
    }

    func handle(type: String, data: [String: Any]) {
        switch type {
        case "level":
            let v = (data["value"] as? Double) ?? 0
            level = level * 0.55 + v * 0.45
        case "state":
            let s = Phase(rawValue: (data["state"] as? String) ?? "idle") ?? .idle
            let newMode = (data["mode"] as? String) ?? mode
            if s == (pendingPhase ?? phase) && newMode == mode { return }       // duplicate: changing nothing must show nothing
            mode = newMode
            requestPhase(s)
        case "transcript":
            if let m = data["mode"] as? String { mode = m }   // the transcript can arrive before any state event
            if conversational {
                if !jobActive { plan = []; steps = [] }      // keep the agent's progress visible while you chat
                result = ""; approval = nil; route = nil
            }
            transcript = (data["text"] as? String) ?? ""
            rating = nil; rateOpen = false; ratingSaved = nil          // a new request: a new run to rate
        case "feedback":
            ratingSaved = (data["saved"] as? Bool) ?? false
        case "notice":
            notice = (data["text"] as? String) ?? ""
            clearNotice(after: 6)              // only the notice goes; the rest of the card stays until you close it
        case "error":
            notice = (data["message"] as? String) ?? "Error"
            flashFor(.error)
            clearNotice(after: 8)
        case "plan":
            plan = (data["steps"] as? [String]) ?? []
        case "step":
            let text = (data["text"] as? String) ?? ""
            let done = (data["done"] as? Bool) ?? false
            let failed = (data["failed"] as? Bool) ?? false
            if let i = steps.lastIndex(where: { $0.text == text }) { steps[i].done = done; steps[i].failed = failed }
            else { steps.append(Step(text: text, done: done, failed: failed)) }
        case "result":
            if speaking { break }                       // the caption is being revealed word by word as it is spoken; don't flash the whole text
            result = (data["text"] as? String) ?? ""
            flashFor(.done)
        case "note":
            if let md = data["markdown"] as? String, !md.isEmpty {
                note = NoteData(noteId: (data["id"] as? String) ?? "", title: (data["title"] as? String) ?? "", markdown: md)
            }
        case "approval":
            approval = (data["text"] as? String) ?? "Approve this action?"
            phase = .awaiting_approval
        case "speech_text":
            result = (data["text"] as? String) ?? result      // words appear as they are spoken
        case "checklist":
            let items = (data["items"] as? [[String: Any]]) ?? []
            checklist = items.map { ChecklistItem(text: ($0["text"] as? String) ?? "", status: ($0["status"] as? String) ?? "pending") }
        case "job":
            jobActive = (data["active"] as? Bool) ?? false
            jobText = (data["text"] as? String) ?? jobText
        case "voice":
            voiceOn = (data["on"] as? Bool) ?? true
        case "music":
            musicTitle = (data["on"] as? Bool) == true ? ((data["title"] as? String) ?? "") : ""
        case "route":
            route = data["kind"] as? String
        case "speaking":
            speaking = (data["on"] as? Bool) ?? false
        case "session":
            session = data["label"] as? String
        default: break
        }
    }


    // Rapid state changes (listening -> transcribing -> thinking within a few ms) used to make the widget blink.
    // A change is shown at once if the last one was a moment ago; otherwise the newest request waits its turn.
    private var lastPhaseChange = Date.distantPast
    private var pendingPhase: Phase?
    private var pendingTask: Task<Void, Never>?
    private let minDwell: TimeInterval = 0.22

    private func requestPhase(_ s: Phase) {
        let wait = minDwell - Date().timeIntervalSince(lastPhaseChange)
        if wait <= 0 || s == .idle || s == .error {
            pendingTask?.cancel(); pendingPhase = nil
            applyPhase(s)
        } else {
            pendingPhase = s
            pendingTask?.cancel()
            pendingTask = Task {
                try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
                guard !Task.isCancelled, let p = self.pendingPhase else { return }
                self.pendingPhase = nil
                self.applyPhase(p)
            }
        }
    }

    private func applyPhase(_ s: Phase) {
        lastPhaseChange = Date()
        let continuous = conversational
        if s == .listening {
            if !continuous || phase == .idle || phase == .done { resetRun() }
            if phase != .listening { listenStart = Date() }        // keep the timer running if we were already listening
        } else { listenStart = nil }
        let hadOutput = !transcript.isEmpty || !steps.isEmpty || !result.isEmpty || !checklist.isEmpty
        if s == .idle && hadOutput && phase != .idle && phase != .listening {
            phase = .done                       // the answer stays on screen until you close it (the X): no timer
            level = 0
        } else {
            phase = s
            if s == .idle { level = 0 }
        }
    }

    func sendInputMode() { send(.inputMode(typed: typing)) }

    func toggleCitrix() {
        citrixMode.toggle()
        Paster.citrixMode = citrixMode
    }

    func toggleVoice() {
        voiceOn.toggle()                                   // optimistic; the daemon confirms with a "voice" event
        send(.voice(on: voiceOn))
    }

    /// Send a typed message: interrupts whatever Prometheus is saying or doing and becomes the newest instruction.
    func sendTyped(_ text: String) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        send(.text(t))
    }

    /// A new, clean conversation (nothing from the old thread carries over); what Prometheus knows about you stays.
    func newConversation() { send(.newChat) }

    /// Forget everything Prometheus remembers (conversation, facts, sessions) and start with a clean slate.
    func startFresh() { send(.fresh) }

    /// Refresh the widget as a whole: forget everything on screen, put every control back to rest and reconnect to the daemon, which
    /// then sends its current state. Nothing the assistant remembers is touched.
    func refresh() {
        clearTask?.cancel()
        resetRun()
        phase = .idle; mode = nil; route = nil; level = 0; flash = nil; speaking = false; stalled = false; typing = false
        jobActive = false; jobText = ""; musicTitle = ""; needsPermission = false; listenStart = nil
        reconnect?()
    }

    /// The X: close the card now that you've read it. Work still running keeps going and reopens the card when it
    /// has something new; Esc (or saying "stop") is what cancels it.
    func dismiss() {
        clearTask?.cancel(); noticeTask?.cancel()
        resetRun()
        if !busy { phase = .idle; level = 0 }
    }

    /// Files for Prometheus to read and keep: the paperclip opens a file picker (set by the app delegate).
    var pickDocuments: (() -> Void)?

    /// Copy text (a transcript, an answer) to the clipboard.
    func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        notice = "Copied"
        clearNotice(after: 1.5)
    }

    var busy: Bool {
        speaking || jobActive || approval != nil || [.listening, .transcribing, .handling, .thinking, .acting].contains(phase)
    }

    private var noticeTask: Task<Void, Never>?
    private func clearNotice(after seconds: Double) {
        noticeTask?.cancel()
        let shown = notice
        noticeTask = Task {
            try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            guard !Task.isCancelled, self.notice == shown else { return }
            self.notice = ""
        }
    }

    func respondApproval(_ ok: Bool) {
        approval = nil
        send(.approval(ok))
    }

    private func resetRun() {
        clearTask?.cancel()
        transcript = ""; notice = ""; plan = []; steps = []; result = ""; approval = nil; route = nil; checklist = []
        rating = nil; rateOpen = false; ratingSaved = nil
    }

    private func flashFor(_ p: Palette) {
        flash = p
        Task { try? await Task.sleep(nanoseconds: 900_000_000); self.flash = nil }
    }

    /// How long the card stays after the last activity (Ctrl+F10 pressed, a reply finished) before shrinking back to the small pill.
    /// Dictation results are glanced at, so they go sooner.
    private var restSeconds: Double { conversational ? 30 : 5 }

    private func scheduleClear(after seconds: Double) {
        clearTask?.cancel()
        clearTask = Task {
            try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            // Never shrink while something is going on (a reply being spoken, a background task, an approval, a recording):
            // wait another round; the next time the widget goes idle this timer starts again from zero.
            while !Task.isCancelled, !self.canShrink {
                try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            }
            guard !Task.isCancelled else { return }
            self.transcript = ""; self.notice = ""; self.plan = []; self.steps = []; self.result = ""; self.checklist = []
            self.rating = nil; self.rateOpen = false; self.ratingSaved = nil
            self.phase = .idle
        }
    }

    private var canShrink: Bool {
        (phase == .idle || phase == .done) && approval == nil && !rateOpen && !speaking && !jobActive
    }
}
