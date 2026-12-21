from __future__ import annotations

import asyncio
import subprocess


class MacOS:
    def run(self, cmd: list[str], *, input: bytes | None = None, text: bool = True, timeout: float | None = None):
        return subprocess.run(cmd, capture_output=True, text=text, input=input, timeout=timeout)

    def osascript(self, script: str):
        return self.run(["osascript", "-e", script])

    async def osascript_async(self, script: str, *args: str, timeout: float = 25.0) -> tuple[int, str, str]:
        """-> (return code, stdout, stderr). Raises asyncio.TimeoutError (after killing the process) if it takes too long."""
        proc = await asyncio.create_subprocess_exec("osascript", "-e", script, *args,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            raise
        return proc.returncode, out.decode(), err.decode()

    def clipboard_read(self) -> bytes:
        return subprocess.run(["pbpaste"], capture_output=True).stdout

    def clipboard_write(self, data: bytes) -> None:
        subprocess.run(["pbcopy"], input=data, check=True)

    def process_rss_kb(self, pid: int) -> int:
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        return int(out) if out.isdigit() else 0

    def find_folders(self, name: str, under: str) -> list[str]:
        return subprocess.run(["mdfind", "-onlyin", under, f'kMDItemFSName == "{name}"c && kMDItemContentType == "public.folder"'],
                              capture_output=True, text=True).stdout.splitlines()

    def open_application(self, app: str, target: str) -> None:
        subprocess.run(["open", "-a", app, target], check=False)

    async def start_playback(self, path: str):
        """Begin playing a sound file; returns a process-like object with wait() and terminate()."""
        return await asyncio.create_subprocess_exec("afplay", path, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)

    async def say_to_file(self, text: str, path: str) -> None:
        p = await asyncio.create_subprocess_exec("say", "-o", path, text)
        await p.wait()

    # ---- text recognition (Vision framework): photos, screenshots, scanned pages ----
    def recognize_text(self, path: str, page: int | None = None) -> str:
        """The text in an image file, or in one page (1-based) of a PDF drawn as a picture."""
        return _ocr_pdf_page(path, page) if page else _ocr_image(path)


def _ocr_cgimage(cg) -> str:
    import Vision
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    req.setUsesLanguageCorrection_(True)
    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg, None)
    ok, err = handler.performRequests_error_([req], None)
    if not ok:
        raise ValueError(f"text recognition failed ({err})")
    found = []
    for obs in req.results() or []:
        cand = obs.topCandidates_(1)
        if cand:
            box = obs.boundingBox()                     # origin bottom-left, 0..1
            found.append((round(1 - box.origin.y - box.size.height, 2), box.origin.x, cand[0].string()))
    lines, last_y = [], None                           # reading order: top to bottom, left to right on a line
    for y, x, t in sorted(found):
        if last_y is not None and abs(y - last_y) < 0.012 and lines:
            lines[-1] += "  " + t
        else:
            lines.append(t)
        last_y = y
    return "\n".join(lines)


def _ocr_image(path: str) -> str:
    import Quartz
    from Foundation import NSURL
    src = Quartz.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(path), None)
    cg = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None) if src else None
    if cg is None:
        raise ValueError("not an image")
    # Flatten onto white: text on a transparent background (screenshots, exported PNGs) reads as black on black.
    w, h = Quartz.CGImageGetWidth(cg), Quartz.CGImageGetHeight(cg)
    ctx = Quartz.CGBitmapContextCreate(None, w, h, 8, 0, Quartz.CGColorSpaceCreateDeviceRGB(),
                                       Quartz.kCGImageAlphaPremultipliedLast)
    Quartz.CGContextSetRGBFillColor(ctx, 1, 1, 1, 1)
    Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(0, 0, w, h))
    Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), cg)
    return _ocr_cgimage(Quartz.CGBitmapContextCreateImage(ctx))


def _ocr_pdf_page(path: str, number: int, scale: float = 2.0) -> str:
    import Quartz
    from Foundation import NSURL
    doc = Quartz.CGPDFDocumentCreateWithURL(NSURL.fileURLWithPath_(path))
    page = Quartz.CGPDFDocumentGetPage(doc, number)
    box = Quartz.CGPDFPageGetBoxRect(page, Quartz.kCGPDFMediaBox)
    w, h = int(box.size.width * scale), int(box.size.height * scale)
    ctx = Quartz.CGBitmapContextCreate(None, w, h, 8, 0, Quartz.CGColorSpaceCreateDeviceRGB(),
                                       Quartz.kCGImageAlphaPremultipliedLast)
    Quartz.CGContextSetRGBFillColor(ctx, 1, 1, 1, 1)
    Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(0, 0, w, h))
    Quartz.CGContextScaleCTM(ctx, scale, scale)
    Quartz.CGContextDrawPDFPage(ctx, page)
    return _ocr_cgimage(Quartz.CGBitmapContextCreateImage(ctx))


