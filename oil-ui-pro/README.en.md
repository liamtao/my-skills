[中文](README.md) · English

# oil-ui-pro

An interface design method for AI agents. It recommends one strong direction and refines it against real screenshots, or explores several side by side when you ask to compare. It works for websites, apps, dashboards, and components, and it can also just review a design.

See more designs at [ui.oiloil.org](https://ui.oiloil.org).

## Installation

Send this to your agent:

```text
Install Oil UI Pro for me: run npx github:oil-oil/oil-cli install oil-ui-pro
```

You can also run the command in your terminal yourself. The first install opens a browser: sign in with the oiloil account you used to purchase it and click “Allow.”

It's ready to use right after installation, with nothing to configure. When a new version is out, your agent mentions it at the end of a reply; ask it to update whenever you like. With Oil UI Pro installed, you don't need the open-source Oil UI. Installing both makes them compete for the same requests.

## Usage

Tell your agent what you need, for example:

- “Use oil-ui-pro to explore a few design directions for this course booking product and build pages I can preview.”
- “Create three designs with different typography, colors, and compositions. Put them on a comparison page so I can choose.”
- “Keep the current brand and layout. Improve this form’s hierarchy, error messages, and mobile experience.”
- “Polish this page using the project’s existing design guidelines.”
- “Design an art-directed landing page for my product—pick 3 distinct styles from `oil-art-landing` so I can compare first.”
- “Review these interfaces and explain what to change and how. Leave the files untouched.”

### Say the goal in one word

Not sure how to describe it? Add a goal word and the part you want changed after the Skill name, for example `/oil-ui-pro simplify the settings page`:

| Goal | What it does |
| --- | --- |
| `improve` | Keeps the current style and fixes alignment, spacing, and hierarchy |
| `simplify` | Removes extra borders, decoration, and repeated information without dropping features |
| `craft` | Replaces the template look with stronger type, tighter color, and refined details |
| `explore` | Shows three different directions so you can pick one |
| `unify` | Gives every page the same colors, corners, and components |
| `mobile` | Fixes the phone layout and leaves desktop alone |
| `review` | Lists problems without changing any code |

Send only the Skill name to see this menu.

Share any brand assets, screenshots, or existing project you have. It can start without references and only asks you questions when the deliverable is unclear.

Intermediate candidates, screenshots, and media caches live in the project’s `.oil-ui` workspace. Final code and production assets are still written back to the project, and existing project conventions take precedence.

## Included free: `oil-art-landing`, `oil-motion-effect` & `oil-ux`

Installing or updating Oil UI Pro automatically installs three companion skills alongside `oil-ui-pro` in your skills directory:

- **`oil-art-landing` (Art-Directed Landing Pages)**: Built specifically for high-craft brand sites and multi-screen landing pages:
  - **Rich desktop & mobile visual anchors + product-tailored derivation**: Spans atmospheric nature (infrared film, polar glacier, sunlit conservatory monstera, wet forest moss), darkroom optics (X-ray, fluted amber glass), print & paper (cotton letterpress deboss, Swiss risograph, sumi-e ink wash), tactile hardware still-life, and dual-device mobile app directions—each chosen preview acts as an anchor adapted to your product, or you can derive a fresh medium from scratch.
  - **Compare directions first, then generate multi-screen layouts**: Preview 3 contrasting directions side by side before generating; mix and match 22 cross-industry module skeletons (hero, steps, split, comparison specs, pricing, FAQ, twilight CTA) while anchoring every screen to the master hero so style never drifts.
  - **Clean art plates + transparent foreground occlusion handoff**: When handed back to `oil-ui-pro` for production code, it strips UI/text cleanly into high-res background plates and extracts transparent foreground layers for true depth and scroll parallax. Browse 20 live interactive examples at [ui.oiloil.org/en/art-landing](https://ui.oiloil.org/en/art-landing/).
- **`oil-motion-effect` (Interface Motion & Feel — also free and open source)**: Gives AI-built interfaces a tactile, high-craft feel—presses respond right away, popovers emerge from their trigger, and exits settle cleanly—with a built-in checker that captures frame-by-frame contact sheets to inspect motion feel. Also available free under MIT in `oil-oil/oil-ui` (`npx skills add oil-oil/oil-ui --full-depth --skill oil-motion-effect`), and installed automatically with Oil UI Pro. See [ui.oiloil.org/en/motion-effect](https://ui.oiloil.org/en/motion-effect/).
- **`oil-ux` (Task Flows & Interaction UX — also free and open source)**: Plans user flows before building screens—keeps only necessary decisions, puts confirmations ahead of irreversible actions, covers interruption recovery and honest feedback, and runs task walkthroughs. Also available free under MIT in `oil-oil/oil-ui` (`npx skills add oil-oil/oil-ui --full-depth --skill oil-ux`), and installed automatically with Oil UI Pro. See [ui.oiloil.org/en/ux](https://ui.oiloil.org/en/ux/).

## How it works

- **One recommendation by default, more when you ask to compare.** It understands the product and its references, selects the strongest internal candidate for your confirmation, then refines it against real screens. When you explicitly ask to compare directions, levels of change, or layouts, it puts the previews on one comparison page and develops only the one you choose.
- **Leave one moment people remember.** Instead of pushing every part of the page, it makes one or two details exceptional, such as the response to a tap, a successful payment, AI at work, or a 404 page. Everything else stays quiet.
- **Independent visual review.** A fresh reviewer inspects desktop and mobile screenshots. Choose up to three rounds of polish or compare directions for overlap.
- **The companion `oil-ux` handles task flows.** It plans new features, simplifies decisions, and checks whether people can resume interrupted work. Oil UI Pro implements the chosen design.
- **Polish a single component to the extreme.** It starts with a visual anchor, such as a realistic product render, takes the palette from it, and picks one graphic motif to carry throughout. From two or three sketches it develops just one: every state gets its own visual, and the main interaction acts directly on the anchor, so results appear as you drag. Review rounds check it up close, and it finishes with a showcase image plus an interaction frame sequence or a page the reviewer can operate directly. It records video only when normal-speed feel needs checking and the reviewer can play it.
- **Work with your existing project.** For a refresh, it evaluates the current design system and recommends a scope. New screens reuse shared components and design tokens.
- **Keep the design system in the project.** After the first page of a new product, or once you pick a direction for an existing one, it writes the confirmed rules into `DESIGN.md` at the project root, so the next conversation and other agents follow the same system. When rules are scattered and contradict each other, it lists every conflict and how it plans to resolve it, then merges them into one file after a single confirmation, without touching product pages.
- **Grow one page into a full set.** When there are several pages to build, it first draws a page map, makes one reference page per page type, pulls shared variables and components out of them, and records them in the design spec. Pages then roll out in batches; after each batch it lines the pages up side by side, finds drift in navigation, buttons and spacing, and fixes it at the source.
- **Revise with a method.** When you say "make it feel more premium", it finds which parts of the screen cause the feeling and turns them into concrete changes. Every round comes with a before/after image and a check that the things you already approved are still intact. When the same comment keeps coming back or comments contradict each other, it tells you the problem is the direction, and suggests two quick drafts to reset it instead of polishing details forever.

There are methods for visual hierarchy, typography, color, spacing, imagery, motion, scroll storytelling, and effects such as light trails, dot patterns, and flowing gradients. It won't push every product into the same style, and it won't add generated images, animation, or effects to every page. It uses them only where they help.

## Built-in style comparison page

When you want to compare designs, it puts them side by side on one page. They can be HTML files, images, or running development pages, and the current version can go first as a baseline. You can switch between desktop and mobile sizes, open each one at actual size, and browse with the arrow keys. Click “Select” on the one you like, paste the copied sentence into your agent, and it carries on from there.

## Version checks

Each time it is used, the Skill checks for a newer version, going online at most once every 10 minutes. It only reads the public version list at ui.oiloil.org and uploads nothing from your project. By default it only tells you about an update; it downloads and replaces nothing unless you explicitly ask it to update. Results are cached in `~/.local/state/oil/` (or `XDG_STATE_HOME` when set; `%LOCALAPPDATA%\oil\` on Windows). It needs Python 3. Set `OIL_NO_UPDATE_CHECK=1` to turn it off.

## Use with

- [oil-tone](https://github.com/oil-oil/oil-tone): Rewrites headings, descriptions and intro copy so they read naturally and clearly, in Chinese or English. Use it when the copy feels machine-written or awkward.
