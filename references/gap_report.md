# Reference DNA — Gap Report (`references/blueprints/` vs `remotion_studio/`)

Проанализировано эталонов: **8**

## Сводка эталонов

| Эталон | Архетип | Длительность | Кадры | Ср. шот | BPM | Breath Gaps | Анализатор |
|---|---|---:|---:|---:|---:|---:|---|
| `anthropic_claude` | `hybrid_broll` | 20.0s | 25 | 0.80s | 109.1 | 3 | `gemini:gemini-3.5-flash-lite` |
| `apple_dont_blink` | `ultra_fast_kinetic` | 118.8s | 35 | 1.89s | 125.0 | 6 | `gemini:gemini-3.5-flash-lite` |
| `cursor_launch` | `dark_ui_hero` | 90.3s | 28 | 3.23s | 115.4 | 12 | `gemini:gemini-3.5-flash-lite` |
| `framer_launch` | `dark_ui_hero` | 36.9s | 12 | 3.08s | 103.4 | 4 | `gemini:gemini-3.5-flash-lite` |
| `linear_agents` | `dark_ui_hero` | 54.9s | 3 | 18.28s | 136.4 | 0 | `gemini:gemini-3.5-flash-lite` |
| `notion_calendar` | `hybrid_broll` | 79.5s | 21 | 3.79s | 142.9 | 12 | `gemini:gemini-3.5-flash-lite` |
| `raycast_launch` | `dark_ui_hero` | 38.5s | 7 | 5.50s | 142.9 | 2 | `gemini:gemini-3.5-flash-lite` |
| `stripe_checkout` | `dark_ui_hero` | 31.6s | 2 | 15.82s | 136.4 | 2 | `gemini:gemini-3.5-flash-lite` |

## Ключевые приёмы по эталонам (`signature_techniques`)

### `anthropic_claude` (`hybrid_broll`)
- Ultra-fast sub-second b-roll rhythmic montage synced exactly to 109.1 BPM
- Breathing gap pauses where shot duration expands before peak phrase drops
- Consistent centered serif typography tracking across diverse organic textures
- Hard cut pacing with zero transitional dissolves for maximum kinetic impact
- **Чего не хватает в Remotion:** Organic micro-texture b-roll generator with natural tactile surfaces (lace, tomato skin, amber liquid); Dynamic horizon-anchored typography that tracks across curved or panning framing; Precision BPM breath-gap pacing controller for automatic shot expansion on key syllables

### `apple_dont_blink` (`ultra_fast_kinetic`)
- Sub-second staccato typography tightly locked to a 125 BPM transient grid
- High-contrast alternating polarity flashes (pure black vs pure white letterboxing)
- Deliberate breath gaps (sub-second silent pauses) breaking the ultra-fast rhythm for comedic or dramatic emphasis
- Precise macro b-roll framing paired with single-word typographic overlays in the exact center of screen
- **Чего не хватает в Remotion:** Dynamic letterbox aspect ratio scaling that punches in and out per cut; Sub-frame audio-reactive flash transitions synced to heavy transient impacts; Rhythmic typographic stutter effects where single words flash across 3 consecutive micro-shots

### `cursor_launch` (`dark_ui_hero`)
- Precise rhythm matching between spoken breath gaps and UI zoom cuts
- Alternating between founder talking-head shots and high-velocity IDE screen recordings
- Subtle cinematic camera push-ins on software code diffs during explanatory monologues
- Clean contextual right-click menu popups synchronized with dialogue cues
- **Чего не хватает в Remotion:** Simultaneous dual-cursor software interaction simulation; Realistic OS window shadow and depth-of-field focus pulling on UI elements

### `framer_launch` (`dark_ui_hero`)
- Precise beat-matched micro-cuts on UI action frames under 0.8 seconds
- Dynamic wireframe bounding box animations outlining layout hierarchies
- Smooth scaling between high-level templates and deep property inspector panels
- Rhythmic audio-synced cursor clicks driving visual transitions
- **Чего не хватает в Remotion:** Real-time responsive breakpoint scaling visualization across multiple device frames; Interactive cursor path recording overlays with click ripple animations

### `linear_agents` (`dark_ui_hero`)
- Simulated AI text generation within a dark mode UI shell
- Smooth panning and zooming across interconnected dashboard panels
- Detailed technical documentation scrolling dynamically in sync with narration
- Minimalist typography framing the product capabilities cleanly
- **Чего не хватает в Remotion:** Interactive AI chat prompt expansion directly inside the app frame; Complex multi-window document and architecture diagram morphing

### `notion_calendar` (`hybrid_broll`)
- Seamless talking-head to screen recording hybrid narrative pacing
- Precise micro-cursor movements and simulated clicks timed exactly to beat drops
- Contextual lower-third intro graphics anchored to Apple-style typography guidelines
- Rhythmic breath-gapped cut patterns syncing dialogue pauses with UI zoom reveals
- **Чего не хватает в Remotion:** Live desktop window chrome zooming with native macOS menu bar integration; Simulated mouse cursor choreography with click ripple micro-interactions; Talking-head founder b-roll interleaving directly with automated product timeline tracks

### `raycast_launch` (`dark_ui_hero`)
- Macro UI zoom on active search items matching audio beat drops
- Sleek dark mode glassmorphism UI overlay on silky 3D fabric background
- Fast kinetic typography lists cycling feature updates on exact BPM grid
- Seamless micro-interactions highlighting real-time input and keyboard shortcuts
- **Чего не хватает в Remotion:** Interactive simulated mouse cursor clicks and typing with organic easing; Dynamic liquid cloth background displacement reacting to UI state changes

### `stripe_checkout` (`dark_ui_hero`)
- High-energy tempo matched closely to 136.4 BPM
- Clean transition from branded intro card directly into live UI workspace
- Step-by-step visual narration of code generation and preview panes
- Seamless integration of mock payment simulation inside a browser frame
- **Чего не хватает в Remotion:** Interactive simulated mouse cursor typing out prompts in real-time; Dynamic split-pane view displaying live code generation side-by-side with preview UI

## Что стоит достроить в `remotion_studio/` (Consolidated Gap List)

1. Organic micro-texture b-roll generator with natural tactile surfaces (lace, tomato skin, amber liquid)
2. Dynamic horizon-anchored typography that tracks across curved or panning framing
3. Precision BPM breath-gap pacing controller for automatic shot expansion on key syllables
4. Dynamic letterbox aspect ratio scaling that punches in and out per cut
5. Sub-frame audio-reactive flash transitions synced to heavy transient impacts
6. Rhythmic typographic stutter effects where single words flash across 3 consecutive micro-shots
7. Simultaneous dual-cursor software interaction simulation
8. Realistic OS window shadow and depth-of-field focus pulling on UI elements
9. Real-time responsive breakpoint scaling visualization across multiple device frames
10. Interactive cursor path recording overlays with click ripple animations
11. Interactive AI chat prompt expansion directly inside the app frame
12. Complex multi-window document and architecture diagram morphing
13. Live desktop window chrome zooming with native macOS menu bar integration
14. Simulated mouse cursor choreography with click ripple micro-interactions
