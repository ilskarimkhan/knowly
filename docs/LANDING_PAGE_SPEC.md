# Knowly Landing Page Specification & Implementation Plan

> **Audience for this document:** Frontend Engineer / Web Designer AI Agent.  
> **Goal:** Build a high-converting, modern, clean, and responsive landing page for **Knowly** — an intelligent, verifiable personal study assistant & scheduler built for students.  
> **Tone & Aesthetic:** Minimalist, editorial, student-focused, fast-loading, zero "AI slop" (no excessive purple gradients, no generic floating robot 3D illustrations, no meaningless buzzword walls). Inspired by clean modern products like Notion, Linear, Raycast, and Apple.

---

## 1. Product Overview & Value Proposition

### What is Knowly?
**Knowly** is a personal study copilot that bridges the gap between chaotic school communications and actual academic performance. 

Students receive assignments scattered across Telegram, WhatsApp, LMS platforms, PDF syllabi, lecture slides, and photos of whiteboards. Generic AI tools (like ChatGPT) hallucinate deadlines, don't know the student's timetable, and offer no verifiable proof of what was assigned.

**Knowly fixes this in 4 concrete steps:**
1. **Ingest & Extract:** The student forwards teacher messages, photos, or lecture PDFs into Telegram. Knowly extracts concrete homework tasks with exact source quotes and presents verifiable proposals.
2. **One-Tap Confirmation:** The student reviews proposals in a clean, Instagram-style feed and confirms them with a single tap.
3. **Realistic Schedule Planner:** Knowly automatically fits 30–45 minute study blocks into the student's actual free windows, preventing cramming and overload.
4. **Active Recall & Drills:** Directly from verified materials, Knowly creates flashcards, revision drills, and quizzes with grounded server-side grading.

---

## 2. Target Audience & Positioning

* **Primary Audience:** High school and university students (ages 15–25) who struggle with procrastination, scattered assignments in messenger group chats, and unorganized exam prep.
* **Secondary Audience:** Self-directed adult learners, college prep students, and parents seeking structured study habits.
* **Core Value Hook:** *"Stop drowning in chat homework. Turn scattered messages and lecture files into an organized daily study plan in one tap."*

---

## 3. Brand & Visual Identity Guidelines

### Color Palette
* **Primary / Accent:** Deep Indigo / Electric Blurple (`#4f46e5` / `#6366f1`) — represents focus and intellect without generic neon AI tropes.
* **Backgrounds:** Clean crisp light (`#f8fafc` / `#ffffff`) and high-contrast dark theme (`#0b0f19` / `#131b2e`).
* **Text / Ink:** Slate Black (`#0f172a` in light, `#f8fafc` in dark), Muted Gray (`#64748b` in light, `#94a3b8` in dark).
* **Subject Accents:** 
  * Physics / Sciences: Deep Indigo (`#4f46e5`)
  * Mathematics: Cyan / Blue (`#0284c7`)
  * Literature / History: Warm Amber (`#d97706`)
  * Languages: Emerald Green (`#059669`)

### Typography
* **Font Family:** Clean sans-serif system stack or modern geometric sans (`Inter`, `Plus Jakarta Sans`, or `-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto`).
* **Headings:** Bold, tight letter-spacing (`letter-spacing: -0.03em`), conversational, direct.
* **Body:** Highly readable, comfortable line-height (`1.6`), max-width 680px for text blocks.

### Anti-Patterns (STRICTLY AVOID):
* ❌ NO generic 3D floating AI glass spheres, robots, or futuristic neon swirls.
* ❌ NO bloated marketing slogans like *"Unlock the magical power of next-gen AI"*.
* ❌ NO fake "10M+ happy users" testimonials or generic stock photo avatars.
* ❌ NO massive full-screen background gradients that drown out content.

---

## 4. Full Page Section-by-Section Wireframe & Copy

### Section 1: Navigation Bar (Header)
* **Left:** Knowly Logo (minimalist `k` monogram in rounded square + `knowly` wordmark).
* **Center (Desktop):** Links: `Features`, `How It Works`, `Daily Feed`, `Privacy`, `FAQ`.
* **Right:** 
  * Dark/Light mode toggle.
  * CTA Button: `Open in Telegram →` (Primary accent pill button, links directly to `@knowlytesting_bot`).

---

### Section 2: Hero Section (Above the Fold)
* **Pill Badge:** `⚡ Built for Telegram & Mobile Web · 100% Verifiable AI`
* **Main Headline:**
  > **Homework scattered across 10 chats?**  
  > **Turn messy messages into a clean study plan in seconds.**
* **Subtitle:**
  > Forward voice notes, assignment photos, or lecture PDFs to Knowly in Telegram. It extracts verifiable tasks, schedules realistic 45-minute focus sessions into your week, and prepares revision flashcards — with zero hallucinations.
* **Action Row:**
  * **Primary CTA:** `[ Open Telegram Bot — It's Free → ]` (triggers bot launch).
  * **Secondary CTA:** `[ Watch 30s Interactive Demo ]` (smooth scroll to interactive feed preview).
* **Trust Badges Row:**
  * 🔒 Zero Data Scraping / Private Vault
  * 📐 Verified Citations (No Fake Deadlines)
  * ⚡ 1-Tap Confirmation
  * 📱 Syncs to iOS / Android / Desktop

---

### Section 3: Interactive Visual Showcase (The "Instagram-Style" Study Feed)
*Show, don't tell.* Render an interactive mockup of a smartphone displaying the **Knowly Telegram Mini App**:
* **Mobile Frame Mockup:**
  * **Top Bar:** `☰ Menu | knowly | ● Online`
  * **Quick Filter Chips:** `[ 🔥 Today ]  [ ⚡ New Proposals (1) ]  [ 📅 Tomorrow ]`
  * **Card 1 (Proposal):** 
    * Subject Pill: `⚡ Physics · High Priority`
    * Title: `Coulomb's Law & Newton's Third Law Problem Set`
    * Meta: `⏱ 45 mins · Due Tomorrow at 18:00 · Found in teacher's Telegram voice message`
    * Actions: `[ ✓ Accept to Schedule ]  [ ✕ Dismiss ]`
  * **Card 2 (Study Block):**
    * Subject Pill: `⏰ Focus Block · Today`
    * Title: `16:00 – 17:30 (90 min window)`
    * Note: `Pre-scheduled study window before soccer practice`
  * **Card 3 (Task):**
    * Subject Pill: `📚 Math · Due Friday`
    * Title: `Linear Algebra Practice Problems #4–12`
  * **Bottom Bar:** `[ 🏠 Feed ]  [ ✓ Tasks ]  [ ◷ Week Plan ]`
* **Interactive Hover/Tap Effect:** Allow visitors to click "Accept" on the proposal card and watch it seamlessly drop into the schedule with an instant celebratory micro-animation.

---

### Section 4: The 4 Core Pillars of Knowly

#### Pillar 1: Messenger Ingestion (From Group Chats to Action)
* **Headline:** Forward anything. Get structured tasks.
* **Description:** Don't write down homework manually. Forward WhatsApp voice notes, teacher announcements from Telegram channels, or upload a 40-page lecture slide deck. Knowly isolates assignments, links the exact quote for proof, and queues them for your approval.
* **Visual:** Split comparison: A messy teacher text message on the left $\rightarrow$ An organized, verifiable Knowly task card on the right.

#### Pillar 2: The Instagram-Style Daily Feed
* **Headline:** An academic feed you actually want to scroll.
* **Description:** Replace intimidating 100-item to-do lists with a clean, chronologically organized daily feed. See what's due today, what's coming tomorrow, and what proposals need your review.

#### Pillar 3: Realistic Focus Block Scheduler
* **Headline:** A timetable that respects your human limits.
* **Description:** You set your available study windows (e.g. weekdays 16:00–18:00). Knowly schedules tasks in optimal 30-to-45-minute focus intervals, warns you if deadlines will collide with exam dates, and exports directly to Apple Calendar, Google Calendar, or Outlook via standard `.ics`.

#### Pillar 4: Active Recall & Exam Drills (Study Station)
* **Headline:** Retain what you study without making flashcards from scratch.
* **Description:** Knowly turns uploaded lecture materials into concise summaries, review flashcards, and practice drills. Server-side grading checks your answers against actual course sources, never inventing false criteria.

---

### Section 5: Comparison Matrix ("Knowly vs. The Alternatives")

| Feature | ChatGPT / Generic AI | Todoist / Notion | **Knowly** |
| :--- | :---: | :---: | :---: |
| **Messenger Integration** | ❌ None | ❌ Manual typing | **✅ Native Telegram bot & Mini App** |
| **Grounded Citations** | ❌ Hallucinates facts | ❌ Manual entry | **✅ Exact document & message proof** |
| **Automated Scheduling** | ❌ Doesn't know your day | ⚠️ Complex manual setup | **✅ Auto-fits tasks into free study windows** |
| **Active Recall & Drills** | ⚠️ Generic prompts | ❌ None | **✅ Generated from your verified files** |
| **Privacy & Security** | ⚠️ Trains on user data | ⚠️ Cloud locked | **✅ Device encrypted vault & 1-click erase** |

---

### Section 6: Privacy & Data Ethics Guarantee
* **Headline:** Your school life is nobody's business.
* **Key Guarantees:**
  * **Private Storage:** Uploaded files and study notes are encrypted with per-user isolated keys.
  * **No Personal Account Scraping:** Knowly connects via official bot webhooks only; personal QR sessions are strictly isolated and never sent to server AI.
  * **Explicit Granular Consent:** AI processing requires explicit student consent and can be revoked at any second.
  * **One-Click Total Erasure:** Full GDPR-compliant data purge deleting all files, vector chunks, and database rows in one tap.

---

### Section 7: Three Simple Steps to Get Started
1. **Open `@knowlytesting_bot` in Telegram:** Press `/start` — no complex app store installs or credit cards required.
2. **Set Your Free Study Hours:** Pick your preferred study times (e.g. daily 17:00–19:00).
3. **Send Homework & Enjoy Peace of Mind:** Forward messages, snaps of worksheets, or lecture PDFs and watch your schedule assemble itself.

---

### Section 8: Frequently Asked Questions (FAQ)

1. **How is Knowly different from ChatGPT?**  
   *ChatGPT gives generic text answers and frequently hallucinates deadlines or facts. Knowly is an end-to-end study management system: it links tasks to real source quotes, schedules study sessions into your personal calendar, and builds structured revision plans.*
2. **Do I need to install an app from Google Play or the App Store?**  
   *No! Knowly runs directly inside Telegram as a lightweight, lightning-fast Telegram Mini App (TMA). It works on iPhone, Android, and Telegram Desktop on Windows/Mac/Linux.*
3. **Can I use it if my teachers send homework in Russian, Kazakh, or English?**  
   *Yes. Knowly natively supports multilingual extraction and document parsing across Russian, Kazakh, and English.*
4. **Can I export my plan to Google or Apple Calendar?**  
   *Yes. In one click, download an `.ics` calendar snapshot and subscribe with your phone's native calendar.*
5. **Is Knowly free?**  
   *The core Telegram assistant and schedule planner are free during the student pilot.*

---

### Section 9: Final Call to Action (Footer CTA)
* **Headline:** Stop cramming at 2 AM. Start studying with clarity.
* **Subtitle:** Join students who manage their school life in Telegram with Knowly.
* **Button:** `[ Launch Knowly in Telegram → ]`
* **Footer Links:** Privacy Policy, Security Runbook, Open Source / Documentation, Contact / Feedback.

---

## 5. Technical Implementation Guidelines for the Landing Page Agent

### Recommended Tech Stack:
* **Option A (Standalone Static / Modern Frontend):** Next.js (App Router) + Tailwind CSS + Lucide Icons + Framer Motion (recommended for smooth micro-animations).
* **Option B (Single HTML/CSS Bundle):** Vanilla HTML5 + modern CSS (variables, grid/flex, clamp, view transitions) + lightweight Alpine.js/JS for zero dependency instant loading.
* **Hosting / Deployment:** Vercel, Cloudflare Pages, or Netlify.

### Responsive Design Rules:
* Mobile-first layout: 360px up to 1440px wide desktop.
* Accessible tap targets (minimum 44px on mobile buttons).
* Dark/Light mode support with `color-scheme` media query and explicit manual toggle.
* Smooth scroll navigation with clear anchor links (`#features`, `#demo`, `#faq`).
* Fast Lighthouse scores (95+ Performance, Accessibility, and Best Practices).

---

## 6. Deliverable Checklist for the Agent
- [ ] Build responsive hero with interactive phone mockup.
- [ ] Implement Instagram-style task cards feed demonstration.
- [ ] Build 4-pillar feature grid with clean icons and zero visual noise.
- [ ] Implement feature comparison table.
- [ ] Add privacy & encryption section.
- [ ] Add FAQ accordion with keyboard navigation.
- [ ] Wire up primary CTA buttons to open Telegram: `https://t.me/knowlytesting_bot`.
