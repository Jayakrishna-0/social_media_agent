# Social video playbook

Short product clips for feeds. People scroll fast and watch muted: the first second decides, captions carry the story,
and every scene shows one thing happening. Rebuilt 2026-12-01.

## 1. Formats

| | Format | Use it for | Shape | Length | Example |
|---|---|---|---|---|---|
| **F1** | **Capability drop** | a new ability, feature or launch ("X can now…") | title card 1.8 s → [caption card 1.2 s → demo 4.5-5 s] ×3 → end line 2.3 s → logo 1.8 s, hard cuts | ~24 s | `agents-drop.html` |
| **F2** | **Micro-loop** | one small, satisfying interaction (an answer appears, a file is found, a step completes) | ONE scene; the camera punches in on the action and back out; the last frame equals the first | ~8 s | `slack-loop.html` |
| **F3** | **Use-case story** | a job done end to end ("prepare the board brief") | macro prompt typing the request → sources → result → a big action button → a confirmation bubble → end line "Your next {thing}," → logo | ~25 s | `board-brief.html` |

How to choose: the post announces something new → **F1**. The post is about one quick win or a single feature moment → **F2**.
The post walks through a workflow, a role or a scenario → **F3**. When unsure, F1.

**F1 details.** The title card says the capability in ≤ 5 words with the accent on the verb or result ("Agents now *do the work*").
Each caption names one job ("Triage every ticket"); its demo shows that job finishing in an app window (workflow steps, prompt → files, chat → confirmation).
End line = "Your next {thing}," + "*already {done}.*". Three demos; two if the clip must be shorter.

**F2 details.** Frame 0 is the resting state, already on screen (no entrance). Around 1 s the interaction happens; ~2.3 s punch in (1.3-1.5x) on its result; hold ~1.8 s; back out; by ~7.6 s everything that appeared has gone again. Check the stills at 0.05 s and 7.95 s: they must look the same. No narration-driven length changes; keep the first and last 0.3 s silent.

**F3 details.** Open on a macro shot of the prompt box (camera already pushed in, 1.1-1.2x) typing the request in plain words.
Sources light up one by one with real app icons. The result is a document/answer card that builds line by line (grey lines, section labels, no invented numbers).
A cursor tagged "You" presses one big action button; a confirmation bubble pops with a chime. End line "Your next {thing}," + "*already {done}.*", then the logo.

## 2. Pacing
- Hard cuts on the beat. A soft whoosh on a few cuts (not every one) and on camera punch-ins.
- Caption cards 1.2 s, ≤ 5 words, on the brand colour. Demo scenes 4.5-5 s: entrance by 0.5 s, the action by 2 s, ≥ 1 s hold on the result.
- With narration a demo stretches to its line + 0.5 s; caption cards keep 1.2 s and have no narration.
- 9:16: centre of interest near the middle (y ≈ 960), app windows full width, keep the top 250 px and bottom 300 px free of key text.

## 3. Copy
- Verbs and outcomes ("Prep every meeting", "already drafted."), not features or adjectives.
- Same idea on screen and in the narration, fewer words on screen.
- Only facts from the post; product UI content is plausible placeholder (neutral names, grey text lines), never a customer, number or quote that is not in the post.
- Brand at the end only: the lockup with the official logo and the URL. No "link in bio", hashtags or emoji in the video.

## 4. Sound
`typing` while a prompt types, `click` on a send/press, `pop` when a step completes or a chip appears, `chime` on the confirmation or result, `whoosh_soft` on some cuts, `riser` ending on the logo, `impact` on the logo. 6-14 per 30 s, gain 0.3-0.6 (0.2-0.4 under narration), ≥ 0.25 s apart, nothing in the last second.
