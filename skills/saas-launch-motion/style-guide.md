# Style guide: SaaS launch films

The moving version of the saas-promo-images look: premium, calm, UI-driven. Every scene is one beat: a short headline lands,
then the product UI shows the result. Rebuilt 2026-12-01; the four film shapes below are the reference patterns.

## 1. Rules
1. **One idea per scene.** Headline ≤ 6 words, one accent word or phrase in the gradient (`<span class="grad">`). At most one supporting line (`.sub`).
2. **Hook inside 2 s.** Scene 1 states the problem or the promise in big type (`.hl.xl`), little or no UI.
3. **The UI is the hero.** Product UI rebuilt as white cards (`.card`, `.search`, `.answer`, `.src`, `.row`, `.badge`, `.tiles`, `.stat`), or real screenshots in a `.browser` frame. Show the result state: "Best match", "Done", "Connected", a highlighted row.
4. **Centre the group.** The headline sits just above its UI and the pair is centred vertically on the frame (`.cam` does this). On wide stages a `.split` scene puts copy left and UI right, both centred on the vertical axis. Never pin a headline to the top edge.
5. **Nothing crosses text.** Icons, cursors, floating cards and transitions never fly across a headline. Labels never collide.
6. **Safe area.** Keep text ≥ 80 px from every edge; on 9:16 keep the top 250 px and bottom 300 px free of key copy.
7. **Legible on a phone.** Headline ≥ 6 % of the short side, body ≥ 2.5 %. If it looks small on the contact sheet, it is too small.
8. **Restraint.** One accent colour (+ green for status), paper/white or dark stage, soft brand glow, light grain. No rainbow gradients, emoji, stock photos, people or 3D blobs.
9. **End on the brand.** The last scene is the logo (official `logo.png` when there is one, never recoloured or redrawn), a tagline headline, the CTA button and the URL.
10. **Sound-off first.** Many watch muted: on-screen text carries the whole message; narration repeats the idea, never adds new facts.

## 2. Motion language
- Ease out for entrances (`power3.out`, `power4.out` for headline reveals), `back.out(1.8)` only for small pops (chips, badges, tiles), `power3.inOut` for camera and transitions. No bounces on text.
- Order inside a scene: headline reveal (0.1-0.2 s) → UI rises (0.3-0.5 s) → details stagger in (0.06-0.2 s apart) → hold ≥ 1 s so it can be read.
- Transitions: `fade` (default, 0.6 s), `zoom` out of the hook, `slide`/`up` between related UI beats, `blur` for a change of topic, `cut` for punchy social rhythm. Vary them but keep one family per film.
- Camera: a slow `S.push` (1 → 1.05) on calm scenes; `S.punch` (1.3-1.5x) onto the detail a line talks about, then back.
- Typing at 22-28 characters per second, with a caret; the send button presses right after.
- Counting numbers over 1-1.4 s, ending ≥ 1 s before the scene ends.

## 3. Reference film shapes
| Shape | Scenes | Length |
|---|---|---|
| **Launch** (`templates/film.html`) | hook headline → prompt typed → answer card with sources → integrations tiles → CTA + logo | 15-20 s |
| **Feature spotlight** | "Introducing X" (`.eyebrow` New + `.hl.xl`) → before (`.soft` greyed card) → after (crisp card, result badge) → 2-3 benefits (`.check`) → CTA | 15-25 s |
| **Proof** | problem headline → 1-3 stats counting up (`.stat`, only real numbers) → how (UI beat) → CTA | 12-20 s |
| **Explainer** | question → 3 steps, one per scene, each with its UI (search, connectors, answer) → summary line → CTA | 20-30 s |

## 4. Type scale (em; MG.init sets the unit)
`.hl` 8.6 · `.hl.xl` 12 · `.hl.l` 10 · `.hl.s` 6.4 · `.sub` 2.9 · `.eyebrow` / `.kicker` 1.9 · `.brand` 3.4 (`.l` 5.6, `.xl` 9) · `.cta` 2.6 · `.stat .v` 12 · `.bignum` 24. On `.split` scenes the headline steps down to 7.

## 5. Aspect ratios
- **16:9 (1920x1080)**: split scenes work; keep one column for hook and CTA.
- **9:16 (1080x1920)**: one column, centre of interest near y = 960, larger cards (`width: 100%` of the safe area), headlines ≤ 4 words per line.
- **1:1 (1080x1080)**: one column, centred, fewer UI rows (2-3), bigger type.

## 6. Sound
Narration lines (vo.js) one per scene, 2-6 s each, placed 0.3 s into the scene. Effects (sfx/): `whoosh_soft` ~0.1 s before a transition, `pop` when a card or chip appears, `click` on a cursor click, `typing` while text types, `riser` ending on the CTA reveal, `impact` once on the main hit or the logo, `chime` on a result. 6-14 effects per 30 s, ≥ 0.25 s apart, gain 0.3-0.6 (0.2-0.4 under narration), nothing in the last second.
