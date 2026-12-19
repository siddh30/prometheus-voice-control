// Types the same sentence in several styles so you can see which one Citrix Viewer keeps in order.
//   swiftc -O scripts/citrix_typing_test.swift -o /tmp/citrix_typing_test
//   /tmp/citrix_typing_test            (then click into the Citrix window within 10 seconds; the terminal needs Accessibility)
// Each style is typed 3 times on its own line, labelled "A1", "A2"... Screenshot or copy the result and count the swaps.
import AppKit

let sentence = "So basically what I am trying to do is ensure that follow up questions by the memory versus collection of inputs for the current workflow are not confused. A user can abandon and may want to pick up that current request, which you probably could do by the context window for the LLM."

let codes: [Character: CGKeyCode] = [
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14,
    "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27,
    "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41,
    "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "`": 50, " ": 49, "\n": 36, "\t": 48,
]
let shifted: [Character: Character] = [
    "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9", ")": "0", "_": "-", "+": "=",
    "{": "[", "}": "]", "|": "\\", ":": ";", "\"": "'", "<": ",", ">": ".", "?": "/", "~": "`",
]
let src = CGEventSource(stateID: .hidSystemState)

func post(_ code: CGKeyCode, _ down: Bool, _ flags: CGEventFlags = []) {
    let e = CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: down)
    e?.flags = flags
    e?.post(tap: .cghidEventTap)
}
func ms(_ n: Int) { usleep(useconds_t(n * 1000)) }

/// Key codes, flat pacing: down, wait, up, wait (what the app does now).
func keysFlat(_ text: String, gap: Int) {
    for ch in text {
        var base = ch, shift = false
        if let s = shifted[ch] { base = s; shift = true } else if ch.isUppercase, ch.isASCII { base = Character(ch.lowercased()); shift = true }
        guard let code = codes[base] else { continue }
        if shift { post(56, true, .maskShift); ms(gap) }
        post(code, true, shift ? .maskShift : []); ms(gap)
        post(code, false, shift ? .maskShift : []); ms(gap)
        if shift { post(56, false); ms(gap) }
    }
}
/// Key codes, human pacing: hold each key `dwell` ms, then start the next one `gap` ms after release.
func keysRoll(_ text: String, dwell: Int, gap: Int) {
    for ch in text {
        var base = ch, shift = false
        if let s = shifted[ch] { base = s; shift = true } else if ch.isUppercase, ch.isASCII { base = Character(ch.lowercased()); shift = true }
        guard let code = codes[base] else { continue }
        if shift { post(56, true, .maskShift); ms(15) }
        post(code, true, shift ? .maskShift : []); ms(dwell)
        post(code, false, shift ? .maskShift : [])
        if shift { ms(10); post(56, false) }
        ms(gap)
    }
}
/// Each character as a Unicode text event (no key code, no layout mapping).
func unicode(_ text: String, dwell: Int, gap: Int) {
    for ch in text {
        for down in [true, false] {
            let e = CGEvent(keyboardEventSource: src, virtualKey: 0, keyDown: down)
            var u = Array(String(ch).utf16)
            e?.flags = []
            e?.keyboardSetUnicodeString(stringLength: u.count, unicodeString: &u)
            e?.post(tap: .cghidEventTap)
            ms(down ? dwell : gap)
        }
    }
}

let styles: [(String, (String) -> Void)] = [
    ("A", { keysFlat($0, gap: 25) }),               // today's app
    ("B", { keysRoll($0, dwell: 45, gap: 15) }),    // human-like hold, quick next key
    ("C", { unicode($0, dwell: 25, gap: 25) }),     // Unicode events, flat
    ("D", { unicode($0, dwell: 45, gap: 15) }),     // Unicode events, human-like
]

print("Click into the Citrix window now. Typing starts in 10 seconds.")
sleep(10)
for (name, run) in styles {
    for n in 1...2 {
        run("\(name)\(n): \(sentence)")
        run(" | "); ms(200)   // no Return key: safe to type into a chat prompt
    }
}
print("Done.")
