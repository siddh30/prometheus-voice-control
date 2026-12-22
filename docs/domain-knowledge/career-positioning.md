# Domain knowledge: career positioning (any job site)

**Use when** the user asks for relevant jobs, where to apply, how to move up, or how they compare with peers ("get me all my relevant jobs", "what can I realistically reach"). It works on any job or networking site (LinkedIn, company career pages, Glassdoor, and so on). It is a method, not data about anyone: the user's profile and resume are read at run time and never written into this file.

## The method, in order
1. **Profile and resume.**
   - Open the user's own profile on the site and read it.
   - Check the agent's saved facts for a resume. If one is saved, use it and do not ask. If none is saved, ask **once** for the latest resume (`ask_user`, file allowed), then save the answer.
   - Write a short structured summary: titles, years of real experience, employers, skills, domains, measurable achievements. **Judge level by years and scope of experience, not by job title** (titles inflate at some employers).
2. **Peer analysis: where did similar people go?**
   - Find people with a similar background: the same or comparable employer, similar years of experience, the same role family.
   - Record where they moved next: company tier, role, how long they stayed.
   - State the limits plainly: the sample is small, public profiles only, and biased towards people who updated their profile. Record the sample size (N). Never present percentages as facts without N.
3. **Buckets.** Default to the **realistic** bucket only: grounded jobs at the user's real level (years and scope first, title last). Offer stretch or ambitious only when the user asks for them. When building buckets, build three, each with example companies, typical titles and what they ask for:
   - **Realistic:** where comparable peers land.
   - **Stretch:** one tier up.
   - **Ambitious:** the aspirational targets.
   Say honestly which bucket the evidence supports. Do not flatter.
4. **Gap analysis for stretch and ambitious buckets.**
   - Compare what that bucket asks for against the profile: skills, scope, seniority evidence.
   - Separate gaps into *showcase* (the user has it but hides it: reword, add numbers, move it up) and *build* (a real skill or experience gap: say what to learn or do).
   - Check claims against the resume. Never invent experience.
5. **Job search per bucket.** Only now search for jobs, one bucket at a time. For each job worth keeping, add it to that bucket's note with the reason it fits and the main gap.
6. **Report.** One short summary: profile in three lines, where peers go, the buckets, the gaps, and the best jobs per bucket.

## Rules
- **Evidence labels:** mark each statement as seen on the site, from the resume, or the agent's inference.
- **Pace and scope:** human-paced, read-mostly. Do not bulk-collect profiles; stop at a small sample. Job sites restrict automated activity.
- **Privacy:** profile data stays on the user's machine. Do not paste it into public files or send it to services other than the site being used.
- **Approvals:** applying, messaging, connecting or uploading a file always needs the user's approval.
- **No repeated questions:** ask for anything missing in one request at the start. Decide the small things and say what was decided.

## What gets saved after a run
- **Sticky note** per bucket (jobs found, fit reason, status).
- **Learnings** (what worked, what failed, and every place the plan changed) go to `learnings.db`, not into this file. This file is hand-written method.
- **Checkpoint** only for the aggregate that was productive (for example the results page for the realistic bucket).
