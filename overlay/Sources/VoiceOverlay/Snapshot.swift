import SwiftUI
import AppKit

/// `VoiceOverlay --snapshot <dir>` renders each state to a PNG for design review (no screen-recording permission needed).
@MainActor
func renderSnapshots(to dir: String) {
    snapshotFlat = true
    try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
    func shot(_ name: String, _ setup: (OverlayModel) -> Void) {
        let m = OverlayModel()
        m.connected = true
        setup(m)
        let view = OverlayView(model: m)
            .background(ProcessInfo.processInfo.environment["SNAP_BG"] == "white" ? Color.white : Color(red: 0.13, green: 0.14, blue: 0.14))
        let r = ImageRenderer(content: view)
        r.scale = 2
        guard let img = r.nsImage, let tiff = img.tiffRepresentation,
              let rep = NSBitmapImageRep(data: tiff), let png = rep.representation(using: .png, properties: [:]) else { print("fail \(name)"); return }
        try? png.write(to: URL(fileURLWithPath: "\(dir)/\(name).png"))
        print("wrote \(name).png")
    }
    do {                                                          // the sticky note for a long, list-shaped answer
        let md = """
        Found 13 VP-level AI roles in New York. The best fits are below.

        ## Agentic AI
        1. [AI Enabled Modernization - Agentic Software Engineer - VP](https://www.linkedin.com/jobs/view/1) **Goldman Sachs**, New York
        2. [Global Head of Agentic Engineering](https://www.linkedin.com/jobs/view/2) **S&P Global**, New York, on-site. *Posted 15 hours ago*

        ## AI/ML leadership in financial services
        - [Applied AI/ML Lead - VP](https://www.linkedin.com/jobs/view/3) **JPMorganChase**, Jersey City, $171K-$260K
          - Fits: led agentic systems in wealth management
        - [Senior VP, AI Strategy Lead](https://www.linkedin.com/jobs/view/4) **BNY**, New York

        | Role | Company | Pay |
        |---|---|---|
        | AI Engineer - VP | Morgan Stanley | $180K-$240K |

        ## Not done
        Couldn't set the location filter to New York; a few results may be in other cities.
        """
        let st = NoteState(NoteData(title: "Relevant roles from my LinkedIn profile", markdown: md))
        st.pinned = true
        let r = ImageRenderer(content: NoteView(state: st).frame(width: 400, height: 560).padding(20).background(Color(red: 0.13, green: 0.14, blue: 0.14)))
        r.scale = 2
        if let img = r.nsImage, let tiff = img.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff), let png = rep.representation(using: .png, properties: [:]) {
            try? png.write(to: URL(fileURLWithPath: "\(dir)/30_note.png")); print("wrote 30_note.png")
        }
    }
    shot("1_idle") { $0.phase = .idle }
    shot("1d_typing") { $0.phase = .idle; $0.typing = true }
    shot("1c_connecting") { $0.connected = false }
    shot("8_assistant_chat") { $0.phase = .thinking; $0.mode = "assistant"; $0.route = "chat"
        $0.transcript = "What's a good way to prepare for a product manager interview?"
        $0.result = "Start by practicing a few product sense questions out loud. Pick a product you use, then walk through who it's for and what you'd improve." }
    shot("9_assistant_action") { $0.phase = .acting; $0.mode = "assistant"; $0.route = "action"
        $0.transcript = "Open the downloads folder"; $0.steps = [Step(text: "Opened /Users/you/Downloads", done: true)]; $0.result = "Opened Downloads" }
    shot("2_listening_dictate") { $0.phase = .listening; $0.mode = "dictate"; $0.level = 0.8 }
    shot("3_transcribing") { $0.phase = .transcribing; $0.mode = "dictate" }
    shot("4_typed") { $0.phase = .typing; $0.mode = "dictate"; $0.transcript = "Open my resume and search for product manager jobs" }
    shot("4b_done_dictate") { $0.phase = .done; $0.mode = "dictate"; $0.transcript = "Open my resume and search for product manager jobs" }
    shot("14_job_search") {
        $0.phase = .acting; $0.mode = "prometheus"
        $0.transcript = "Can you find the best jobs for me based on my resume saved locally"
        $0.checklist = [ChecklistItem(text: "Read resume from local files", status: "done"), ChecklistItem(text: "Extract profile and key skills", status: "done"),
                        ChecklistItem(text: "Search LinkedIn Jobs for matching roles", status: "in_progress"), ChecklistItem(text: "Open top 6-8 postings", status: "pending"),
                        ChecklistItem(text: "Score each posting against resume", status: "pending"), ChecklistItem(text: "Report ranked shortlist with links", status: "pending")]
        $0.steps = [Step(text: "Opening linkedin.com/jobs/search", done: false)]
        $0.result = "Got your resume. Now searching LinkedIn for the best matching roles."
    }
    shot("10_prometheus_checklist") {
        $0.phase = .acting; $0.mode = "prometheus"
        $0.transcript = "Find a lofi playlist on YouTube and play the first one"
        $0.checklist = [ChecklistItem(text: "Open YouTube search", status: "done"), ChecklistItem(text: "Pick the first real result", status: "in_progress"),
                        ChecklistItem(text: "Press play", status: "pending")]
        $0.steps = [Step(text: "Opened youtube.com", done: true), Step(text: "Clicking: first video result", done: false)]
        $0.result = "Found it. Opening the first result."
    }
    shot("15_typing_working") {
        $0.phase = .listening; $0.mode = "prometheus"; $0.typing = true; $0.jobActive = true
        $0.transcript = "Can you open linkedin"
        $0.checklist = [ChecklistItem(text: "Opened https://www.linkedin.com", status: "done")]
        $0.result = "Opened https://www.linkedin.com"      // restates the checklist: must not appear twice
    }
    shot("25_long_rated") {                                        // a long quote and a finished run: it must fit, scroll, and offer thumbs
        $0.phase = .idle; $0.mode = "prometheus"
        $0.transcript = "Okay, now check my profile and see what my profile looks like and based on that, open another LinkedIn tab which can tell me the best jobs for me. Also you may want to open another tab which will also tell me all posts regarding any positions for my particular profile."
        $0.checklist = [ChecklistItem(text: "Open new LinkedIn tab", status: "done"), ChecklistItem(text: "Search posts for VP AI/ML job openings", status: "done"), ChecklistItem(text: "Read and surface the best post results", status: "done")]
        $0.result = "Your profile looks great: VP, Applied AI/ML Lead in the New York City area with 1,766 followers. The posts tab is open and already showing great results."
    shot("26_prometheus_listening") {                              // the widest status row: chip, glyph, status word, timer and every button
        $0.phase = .listening; $0.mode = "prometheus"; $0.listenStart = Date().addingTimeInterval(-44); $0.voiceOn = false
    }
        $0.rating = "down"; $0.rateOpen = true
    }
    shot("31_your_turn") {                                         // the agent asked something: waiting for you, no thumbs
        $0.phase = .done; $0.mode = "prometheus"
        $0.transcript = "Can you give me all the relevant jobs from my profile on LinkedIn?"
        $0.result = "Before I search: do you have any dream companies, and what are you aiming for next in your career? If you'd like, add your resume with the paperclip in the widget so I can match against it. Or say \"go ahead\" and I'll use your LinkedIn profile."
    }
    shot("33_typed_green") { $0.phase = .done; $0.mode = "dictate"; $0.transcript = "Send the deck to the team by Friday." }
    shot("34_thinking_yellow") { $0.phase = .thinking; $0.mode = "prometheus"; $0.transcript = "Find jobs for me" }
    shot("35_listening_f10") { $0.phase = .listening; $0.mode = "prometheus" }
    shot("36_done_green") { $0.phase = .done; $0.mode = "prometheus"; $0.transcript = "Open my LinkedIn profile"; $0.result = "Your LinkedIn profile is open." }
    shot("32_working_paperclip") { $0.phase = .acting; $0.mode = "prometheus"; $0.transcript = "Find jobs for me" }
    shot("11_music") { $0.phase = .music; $0.mode = "prometheus"; $0.musicTitle = "Queen – Bohemian Rhapsody (Official Video Remastered)" }
    shot("13_long_speaking") { $0.phase = .thinking; $0.mode = "prometheus"; $0.speaking = true
        $0.transcript = String(repeating: "Here is a long answer that keeps going so the caption has to grow and then scroll to follow the newest words. ", count: 2) }
    shot("12_text_only") { $0.phase = .idle; $0.voiceOn = false }
    shot("5_action") { $0.phase = .acting; $0.mode = "action"; $0.transcript = "Open the downloads folder" }
    shot("6_agent_plan") {
        $0.phase = .thinking; $0.mode = "agent"; $0.session = "SESSION · TURN 2 · 4 MIN"
        $0.transcript = "Find me product manager jobs on LinkedIn that fit my resume"
        $0.plan = ["Read resume from ~/Documents", "Search LinkedIn for PM roles", "Rank by fit and summarize"]
    }
    shot("7_agent_approval") {
        $0.phase = .awaiting_approval; $0.mode = "agent"; $0.session = "SESSION · TURN 2 · 4 MIN"
        $0.transcript = "Apply to the first one"
        $0.steps = [Step(text: "Reading resume.pdf", done: true), Step(text: "Opened LinkedIn job: Senior PM, Stripe", done: true)]
        $0.approval = "Click 'Easy Apply' on Stripe — Senior PM?"
    }
}
