# Image generation: change history

This document records every change made to image generation in this project: what changed, why, and what prompted it. It is in chronological order and ends with a description of how images are made today.

For the overall system design, see [ARCHITECTURE.md](../ARCHITECTURE.md) (section 5 covers images).

---

## 1. How images are made today

Most of the image code is in [app/agents/image_generator.py](../app/agents/image_generator.py). When a post needs a generated image, the steps are:

1. **Plan.** A text LLM, the Image Generator agent at temperature 1.0, receives:
   - `PLANNER_RULES`, a structured creative brief: context, three concepts with the best one chosen, specifics, tone and limitations;
   - `FACT_RULES`: only facts from the post, and no brand name in image text;
   - the user's own request, which has top priority;
   - the brand name (as context only), the offer, and the first 1,500 characters of the post.

   It returns an `ImagePrompt`: the scene description, a headline, a subheadline, 3–4 features written as "Title: description", a call to action, a one-sentence concept, and alt text.
2. **Clean the words.** `drop_brand_mentions` removes any text that names the brand. `ground_texts` drops any text containing a number that the post doesn't state.
3. **Build the word list.** `image_texts` produces the exact words allowed on the image: the headline, the subheadline, each feature title and its description, the offer (if it is 8 words or fewer) and the call to action (if it is 4 words or fewer).
4. **Fetch the logo.** `fetch_logo` downloads the website's real logo. A random corner is picked for it, and the image model is told to keep that corner clear.
5. **Build the final prompt.** `final_image_prompt` combines:
   - the planned scene;
   - `DESIGN_RULES`, which cover quality, colour, typography, the feature list, text-free device screens, no footer or watermark, never drawing the brand's own logo, and no placeholder text;
   - a canvas rule from `IMAGE_SIZE` (portrait, square or landscape);
   - the brand colour;
   - the corner to keep free for the logo;
   - the exact words allowed on the image.
6. **Generate.** The image provider calls the OpenAI image API with `IMAGE_MODEL`, `IMAGE_SIZE` and `IMAGE_QUALITY`.
7. **Check the text.** A vision LLM at temperature 0 reads every word on the image.
   - If an approved word is misspelled, or 2 or more unrequested words appear, the image is regenerated **once**, with the problems spelled out.
   - The better of the two attempts is kept.
   - Anything still wrong becomes a warning on the review screen.
8. **Add the logo.** `add_logo` places the real logo, small and on a white plate. If the chosen corner turns out to be busy, it moves to the calmest corner.

Images in the "illustration" style skip the word list, the design rules, the text check and the logo, and never contain text. An uploaded image is always reused as is and never replaced.

**Settings** (in `.env`, read when the server starts):

| Setting | Default in code | Recommended | Notes |
|---|---|---|---|
| `IMAGE_MODEL` | `gpt-image-2` | `gpt-image-2` | `gpt-image-1-mini` is cheaper but clearly worse at text and design (see 2.15). |
| `IMAGE_SIZE` | `1024x1024` | `1088x1360` | A 4:5 portrait: the tallest Instagram accepts, and it fills the most of the feed. Costs about 1.4× more per image. |
| `IMAGE_QUALITY` | `medium` | `medium` | `high` is about 4× the cost. |
| `IMAGE_TEXT_CHECK` | `true` | `true` | Turns the read-back text check on or off. |

> **Check your `.env`.** The last time it was checked in this session, it still had `IMAGE_MODEL=gpt-image-1-mini`. The editor had saved over the change to `gpt-image-2`. Set both recommended values yourself, then restart the server.

---

## 2. Timeline of changes

Each entry lists what prompted the change, what was changed, and why.

### 2.1 From random pictures to posters

- **Prompted by:** "when the image is generating make it as a poster rather than some random creation, mention the website key points".
- **Before:** the image was a text-free illustration of the topic.
- **Changed:**
  - Posters became the default: a headline of 8 words or fewer, 2–3 key points with icons, a call-to-action button, and the website domain in a footer.
  - A new `image_style` preference (`poster` / `illustration`) kept the old style available.
- **Why:** image models misspell long text. So each text was kept short, quoted exactly in the prompt, and the model was told to draw only those words.

### 2.2 Promotional ad creatives

- **Prompted by:** "this is a promotions posting automater, I need posts like promotional posts, ads… not a simple description and plain image".
- **Changed:**
  - A new ad-creative brief: a hero image of the benefit, studio-style lighting, a benefit headline, check-mark benefits, an offer badge and a call-to-action button.
  - The brand colour is read from the website's `theme-color`. Only a valid hex code is accepted, so page text can't get into the prompt.
  - An **Offer or deal** field and a **Post style** choice (Promotional / Informative) in the web app. "Poster" was renamed **Ad creative**.
  - Image quality defaulted to `high`.
- **Why:** the model was capable; the plain results came from instructions that asked for informative posters.

### 2.3 Art-director rework: no website and no template

- **Prompted by:** "this is worst and dont mention the website name in image and make it creative". The example image had the website name, real third-party logos and a generic SaaS look.
- **Changed:**
  - No website or brand name on the image; the brand is given to the planner as context only.
  - One creative idea per ad: a visual metaphor, an "after" moment or a single bold object.
  - 8 rotating art styles.
  - A list of clichés to avoid.
  - Much less text: a headline of 6 words or fewer, an offer badge and a short call to action.
  - Bug fix: a call to action longer than 4 words was being cut mid-phrase. It is now left off instead.
- **Why:** the fixed layout made every ad look alike, and the model filled gaps with stock "tech" imagery.

### 2.4 Real logo on the image, tool icons, lower cost

- **Prompted by:** "actually that [tool logos] was good, and also add the website logo onto the image… the costing of image is too high".
- **Changed:**
  - Icons of tools the post names, such as Slack or Jira, were allowed again.
  - `fetch_logo` downloads the site's real logo, and `add_logo` composites it onto the finished image on a white rounded plate. The image model is told to keep that corner clear and never to draw the logo itself.
  - Links in a script are now also read.
  - The default `IMAGE_QUALITY` was lowered to `medium`. `gpt-image-1-mini` was suggested to save more.
- **Why:** image models can't draw a real logo accurately, so code adds the real file instead.

### 2.5 More creative ideas, no repeats

- **Prompted by:** "i want image to be more creative".
- **Changed:**
  - The planner proposed three ideas using ad techniques (visual pun, exaggeration, before/after and so on) and kept the boldest.
  - A per-agent temperature setting: the image planner runs at 1.0, while the other agents stay factual.
  - Each ad's concept and art style were saved, so the next ad on the same topic avoided them.
  - The web app shows each image's idea under it.
- **Why:** more variety at no extra image cost, since only the cheap text step changed.

### 2.6 Style library from 8 reference ads

- **Prompted by:** "train these images, I need styles like this" (8 example ads).
- **Changed:**
  - 8 written "style recipes" (`app/tools/ad_styles.py`), with brand-neutral layout descriptions.
  - A `learn_styles.py` command to add recipes from a folder of images.
  - Subheadlines and 2–4 feature lines were added.
  - The logo was placed top-left.
- **Why:** image models can't be fine-tuned on pictures. Turning each reference into a written recipe was the closest workable option.

### 2.7 Logo fixes, realism and the user's request first

- **Prompted by:** "the logo is covering the information and logo is too big… use random edges… images need to be realistic… understand the user requirement". Then: "it was not mentioning the logo correctly".
- **Changed:**
  - **Wrong logo (Adecco).** The logo finder had taken a customer logo from a "trusted by" strip. Now only a logo in the page header or navigation counts, or one whose own file name or description names the brand. Partnership images ("X and Y logos") are excluded. Otherwise the site's app icon is used.
  - A second fix for ElevenLabs: the site serves every image from its own address, so matching on the address let customer logos through. Only the file name and description are checked now.
  - **Logo size.** At most 15% of the image width and 8% of its height.
  - **Logo placement.** A random corner (`CORNERS`), then a "busyness" measurement after generation; a busy corner moves the logo to the calmest one.
  - **Realism.** A photorealistic direction, with no holograms or robots unless the user asks for them.
  - **The user's request first.** The user's own words now reach the image planner as the top priority.
  - **Brand name.** It is never put in image text: the model misspelled "ElevenLabs" as "ElovenLabs". `drop_brand_mentions` enforces this in code.

### 2.8 "Zero tolerance" for misspellings and invented facts

- **Prompted by:** "the picture got misspelled… I need 0 tolerance".
- **Changed:**
  - Text was typed onto the image by code (`app/utils/text_overlay.py`, setting `IMAGE_TEXT_MODE=code`) instead of drawn by the model.
  - `ground_texts` was added: any image text with a number the post doesn't state is dropped.
  - A fact checker for post text was added. It was **removed again** at the user's request ("we dont need fact check") because it stopped valid posts and multiplied token use (about 14,000 tokens and 6 calls for the content step).
- **Why:** no model setting guarantees zero errors. Only changing the process could.

### 2.9 Varied overlay layouts

- **Prompted by:** "the pictures are generating the same for every command… I gave you many styles".
- **Changed:** the code-typed text renderer got 8 layouts (one per style), varied colour palettes when the site has no brand colour, and composition hints so the model keeps the text area calm.
- **Why:** the first text overlay used one layout (a navy panel on the left) for every ad.

### 2.10 Back to model-drawn posters with a text check

- **Prompted by:** "do u call this images?? do u call this posters, and the token consumption is high as well".
- **Changed:**
  - The image model draws the whole poster again, text included.
  - New automatic text check: a vision read at temperature 0, near-miss detection (`spelling_errors`), one regeneration, then warnings.
  - Token cuts in other steps: less website text for analysis and writing, shorter search results, and a shorter post excerpt (1,500 characters) for the image planner.
- **Why:** code-typed text was exact but looked like a flat template over a photo. A designed poster plus an automatic check gives most of the accuracy without the flat look.

### 2.11 Everything cleared; "product in action" style

- **Prompted by:** "the images look like pamphlets, clear all the instructions and references… let's give new instructions". Plus a link to an X account's posts.
- **Removed:**
  - the style recipes (`ad_styles.py`, `data/ad_styles*`);
  - `learn_styles.py`;
  - the code-typed text (`text_overlay.py`, `IMAGE_TEXT_MODE`);
  - the recent-concept and art-style history;
  - the style fields in the schemas.

  A backup is at `D:\socal_post_generator\image_rules_backup.zip`.
- **Kept**, because these are about accuracy rather than style: number grounding, no brand name in image text, the real logo, and the text check.
- **New:** two editable lists at the top of `image_generator.py`: `PLANNER_RULES` (what to plan) and `DESIGN_RULES` (how to draw it). They were filled with a calm "product in action" style based on the X post: a pastel background, a floating app card, and a speech bubble.

### 2.12 Six creative treatments

- **Prompted by:** "i need more creativity and promotional way of pic".
- **Changed:** a bold ad look (big headline, glowing gradient, call-to-action button and offer sticker) and six rotating `CREATIVE_TREATMENTS`: burst, before/after, giant object, hand-held, spotlight and orbit.

### 2.13 Seven reference flyers

- **Prompted by:** seven flyer images and "I need the output as creative as they are".
- **Changed:**
  - 7 rotating layouts, one modelled on each flyer.
  - A large headline with highlighted key words, a realistic device mockup, 3–4 feature icons, a glossy button.
  - A footer with the website domain (`display_domain`).
  - The logo placed at the top.
  - Images kept square, because Instagram rejects images taller than 4:5.

### 2.14 Blur, misspellings, a "watermark"; switch to gpt-image-2

- **Prompted by:** "the phone image was blurry and misspelled and there is another watermark at the bottom-right corner, and change the model to gpt-2".
- **Found:**
  - The "watermark" was the website footer, which the model had misspelled as "© fyedo.cil".
  - The blurry screen held invented words ("Dered tha mons").
- **Changed:**
  - The website footer was removed from images, along with `display_domain` and the `website` input.
  - Device screens must be built from visuals only, with no letters, words or numbers.
  - No footer, copyright symbol, signature or watermark is allowed.
  - The text check also catches **unrequested** words (`extra_words`). Two or more trigger the retry.
  - `IMAGE_MODEL` was switched to `gpt-image-2` in `config.py` and `.env`. No "gpt-2" model exists; `gpt-image-2` is enabled on the key.

### 2.15 Richer design rules; the model was the main problem

- **Prompted by:** "still worst creativity, the worst I've seen so far".
- **Found:**
  - The user's editor had saved `.env` back to `gpt-image-1-mini`, so the server never used `gpt-image-2`.
  - The per-image token log (`Image API (<model>)`) showed which model each image actually used.
- **Changed:** stricter quality rules (premium 3D rendering, depth and materials; never flat clip art) and fewer, simpler words.
- **Measured:** the same post and rules were run on both models. Nothing was published.

  | Model | Result |
  |---|---|
  | `gpt-image-1-mini` | Flat look, features printed twice, "documemt" |
  | `gpt-image-2` | Rich 3D scene, every word correct, clean screens |

### 2.16 References removed; brief structured as in the Planable article

- **Prompted by:** "remove the references and [the planable.io social-media AI prompts article], try the prompts and let's see the output".
- **Found:** the article's 50 prompts are all for text (captions, threads, polls); none is for images. Its advice on how to structure a prompt was applied instead.
- **Changed:**
  - `CREATIVE_TREATMENTS` and the 7 reference layouts were removed.
  - `PLANNER_RULES` became a structured brief: **Context** (a senior art director), **Versions** (three concepts, keep the most memorable), **Specifics** (subject, setting, composition, camera, lighting, colour, rendering), **Tone** (matched to the post) and **Limitations** (no clichés, no invented names, prices or numbers).
  - The logo goes to a random corner.
- **Measured:** one `gpt-image-2` test image. It was clean, correctly spelled and professional, but it used a familiar "holographic screens" look.

### 2.17 Portrait size and more feature text (latest)

- **Prompted by:** "can we generate a larger image?", then "which one is best", then "yes make the code change and more text of features on the image".
- **Size decision:** `1088x1360` (4:5).
  - It is the tallest shape Instagram accepts.
  - It fills about 25% more of the screen than a square on Instagram and LinkedIn.
  - X shows a cropped preview and the full image when tapped.
  - `gpt-image-2` requires both sides to be divisible by 16.
- **Changed:**
  - `canvas_rule(size)`: the prompt describes a portrait, square or landscape canvas based on `IMAGE_SIZE`, instead of always saying "square". For portrait: headline at the top, hero visual in the middle, features and call to action below.
  - The planner returns 3–4 features as "Title: description", for example "Instant answers: find any document in seconds".
  - `split_feature` splits each feature; `image_texts` emits a "Feature title" and a "Feature description" for each.
  - A new design rule draws each title bold, with its description smaller underneath, next to a matching icon, in a neat list or grid.
  - The text check reads the image at 1024 px (previously 768), so the smaller description lines are read reliably.
- **Verified:** the publishing step (`post_formatter` → `convert_for_platform`) re-encodes each image per platform and keeps the aspect ratio, so 4:5 images work everywhere.
- **Not yet done:** no real image has been generated with these settings.

---

## 3. Files touched

| File | Change |
|---|---|
| `app/agents/image_generator.py` | Rewritten several times. Now holds `PLANNER_RULES`, `DESIGN_RULES`, `FACT_RULES`, the word cleaning and grounding, `canvas_rule`, `split_feature`, `image_texts`, `final_image_prompt` and the text check (`spelling_errors`, `extra_words`, `_check_spelling`). |
| `app/schemas/post_schema.py` | `ImagePrompt` fields are now `prompt`, `alt_text`, `headline`, `subheadline`, `key_points`, `call_to_action` and `concept`. The style fields were removed. `ExecutionRecord.image_art_style` is kept so old history still loads. |
| `app/agents/orchestrator.py` | Passes the user's request, brand, colour and logo candidates to the image step. The recent-style history was removed. |
| `app/config.py` | `image_model` defaults to `gpt-image-2`, `image_quality` to `medium`, and `image_text_check` to `true`. `IMAGE_TEXT_MODE` was removed. |
| `app/tools/website_tools.py` | Brand colour from `theme-color`; logo detection (header or navigation, name matching, partnership images excluded). |
| `app/utils/media_handler.py` | `add_logo` with a size cap, `CORNERS` and a corner "busyness" check. `convert_for_platform` re-encodes images per platform. |
| `app/web/index.html`, `app/web/app.js` | Offer field, Post style choice, "Ad creative" label, and the image idea shown under the image. |
| `README.md`, `ARCHITECTURE.md`, `docs/architecture.svg` | Kept in step with each change. |
| **Deleted** | `app/tools/ad_styles.py`, `app/utils/text_overlay.py`, `learn_styles.py`, `data/ad_styles*`. A backup is in `image_rules_backup.zip`. |
| **Tests** (in `D:\socal_post_generator\tests_backup.zip`) | The style tests were removed. The tests cover the structured brief, text-free screens, no footer, unrequested text triggering a retry, feature title and description, and the canvas rule. They use a fake image generator and mock connectors; nothing is published. |

---

## 4. Lessons learned

- **Rules matter, but the model sets the ceiling.** Several rounds of rule changes were judged on `gpt-image-1-mini` output. The switch to `gpt-image-2` made the largest single difference. Check the token log (`Image API (<model>)`) before judging a rule change.
- **Text accuracy versus design.** Text typed by code is always spelled right but looks flat. Text drawn by the model looks designed but can be misspelled. The current balance:
  - the model draws the text, but only from short words the code has approved;
  - device screens contain no words;
  - the text is read back, with one retry;
  - anything still wrong appears as a warning in review.
- **Fixed layouts cause sameness.** Fixed templates, recipes and rotations all ended up looking repetitive or like pamphlets. A structured brief that designs each image for its own post gave the best result.
- **Anything with letters is a risk.** The website footer and the text on device screens produced the misspellings that looked like a watermark. Each word added to an image is another chance for an error.
- **Keep accuracy rules separate from style rules.** `FACT_RULES`, number grounding, brand-name removal, the real logo and the text check survived every style rewrite, because they don't depend on the creative direction.

---

## 5. Open options (not started)

- Add holograms and futuristic interfaces to the list of clichés to avoid.
- Make the written post text match the short style of the X account.
- Post to WhatsApp groups.
- Add another image provider (for example Ideogram). Each needs its own API key; the provider layer in `app/tools/image_tools.py` is built to swap.
