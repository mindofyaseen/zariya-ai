# Unseen: Product Review and Plan (updated 2026-12-10)

A product level look at how to make Unseen better and more original. Written with the product brainstorming and roadmap skills. This is a proposal for discussion, not a decision.

**Out of scope for this document (user decision, 2026-12-10):** the UI (the teammate owns it) and sessions with real blind users. Both are parked, not forgotten.

## 0. The new direction: one personal assistant, simple to use

**User decision (2026-12-10):** the product has become too complex. Unseen should feel simple: one AI assistant that talks with the blind student, understands what they want, does the work for them and keeps their things in order.

**What the student experiences:** they just talk. "Read this photo for me." "Where is the top of the curve?" "Teach me Ohm's law." "What homework do I have?" "Speak slower." The assistant answers in a natural voice and does the task. No menus, no feature names to learn.

**How it works (simple version):**
1. The student speaks or types. One route, `POST /api/assistant`, receives it.
2. The guardrail checks the words. The model (Nova 2 Lite, then Qwen3-VL as fallback) picks **one tool** from a fixed list.
3. The tool is our existing feature, run by our own code. The model never invents numbers: answers about a diagram are **computed** by the engine (idea A below becomes one of the tools).
4. The reply is spoken with the student's chosen Polly voice.

**The tools (all already built, now behind one voice):**

| The student says | Tool | Existing feature |
|---|---|---|
| "Read this photo" | `open_photo` | Photo to Tactile |
| "Show me y equals x squared" | `open_equation` | Equation to Tactile |
| "Find a circuit diagram" | `open_library` | Open Tactile Library, presets |
| "Next point", "Where am I?" | `explore` | Engine cursor and landmarks |
| "What is the slope here?" | `ask_diagram` | Function sampler, circuit solver, polygon measures |
| "Teach me hyperbolas" | `study` | Curriculum, study lessons |
| "Give me a question" | `practice` | Practice, hint ladder, mastery |
| "What homework do I have?" | `homework` | Solve and Draw Back homework |
| "Join class 123456" | `join_class` | Live Classroom |
| "Speak slower", "Use a male voice" | `settings` | Voice catalog and styles |
| "Print this for touch" | `export` | Braille and 3D print |

**Personal, but private:** the assistant remembers the student's voice settings, level, recent topics and progress **in the browser only**. A short summary goes with each request. Nothing the student says is stored or logged on the server (our existing rule).

**Why this is the right move:** it hides 40 features behind one conversation, it fits a voice first audience, and most of it already exists. The new work is the assistant route, the tool list and good tests, not new features.

**Honest risks:**
- The model may pick the wrong tool. Fix: a test set of 100 sample sentences with the right tool, scored like the golden set, before it goes live.
- Each turn costs a model call and adds about 1 to 3 seconds. Fix: the local voice grammar (ADR-022) answers simple commands like "next" with no model at all.
- A wrong answer is worse than no answer. Fix: numbers always come from the engine; if no tool fits, the assistant says so plainly.

**Keeping things managed:** one entry point for students, one tool list in one file, one test set for the assistant and one plan document (this file). New features only arrive as a new tool, never as a new screen.

## 1. Where we stand

The backend has about 40 features and 302 passing tests: the sound engine, Photo to Tactile with auto repair, Equation to Tactile, 50 curriculum topics, mastery, Live Classroom, Braille and 3D print export, the AI tutor, Polly voices, voice control and privacy.

Today Unseen mostly lets a student **listen to** a diagram. The next leap is to let a student **question it, build it and own it**. That is where the innovation is.

## 2. What is already strong

| Strength | Why it matters |
|---|---|
| Hardware free: a browser and headphones | Tactile graphics cost thousands of dollars |
| Photo to Tactile with honest confidence and auto repair | 14 of 15 test images fully right after repair (9 before); a measured AI claim |
| Equation to Tactile with no AI | Always exact |
| One tactile layout for swell paper, embosser and 3D print | Something a student can hold |
| Live Classroom | Teacher moves a graph and every student hears it change |
| Hand built curriculum, never AI generated | Content a teacher can trust |

## 3. A warning before new ideas

Our main weakness is **breadth over depth**: many features, each a little shallow. New ideas should make the core loop deeper (understand a diagram, then answer, then create), not add another separate feature. Every idea below is judged on that.

## 4. The ideas

### A. "Ask the diagram": exact answers, computed, not guessed
A student asks out loud: "What is the slope at x equals 2?", "How much current goes through R2?", "What is angle C?" The AI only turns the question into a structured request. The engine **computes** the answer from the diagram (we already have the exact function sampler, the circuit solver and the polygon measures). The answer is spoken, and the cursor moves to the spot.
- **Why it is new:** other AI tutors guess. Ours computes, so it cannot invent a number.
- **Builds on:** the tutor, the circuit solver, `polygonLandmarks`, the voice grammar.
- **Effort:** medium. **Innovation:** high.

### B. "Draw by ear": the student builds, the engine checks
A blind student builds a diagram by voice or keyboard: "Add a 10 ohm resistor between A and B", "Plot y equals x squared minus 4", "Make a triangle with sides 3, 4 and 5". The engine draws it, plays it back, solves it and says what is wrong ("Your circuit is open at node C").
- **Why it is new:** blind students almost never get to *create* STEM diagrams. Here they move from listener to maker.
- **Builds on:** the keyboard grammar (move, mark, connect), Solve and Draw Back homework, the solver and repair.
- **Effort:** medium. **Innovation:** very high.

### C. Exact curves from photos (curve fit repair)
For photos of graphs, the model reads a few points, then the engine fits the best known family (line, parabola, sine, exponential) and snaps to an exact expression such as `y = x^2 - 4`. The student then hears a perfect curve, not a wobbly copy.
- **Why it matters:** this does for graphs what M4 repair did for shapes and circuits. It is measurable with the golden set.
- **Effort:** small to medium. **Innovation:** medium, high for accuracy.

### D. Whole textbook page to an audio lesson
One photo of a full page: the system splits it into text, equations and diagrams, converts each part, and builds one lesson in reading order, with a question at the end from the curriculum.
- **Why it matters:** teachers think in pages, not single diagrams. This is our planned M5, reframed around a page.
- **Effort:** large. **Innovation:** high.

### E. Hear a 3D surface
Sonify `z = f(x, y)`: the student moves across the surface; height is pitch and slope is a stereo tilt. Peaks, valleys and saddle points are landmarks.
- **Why it is new:** few tools let a blind student explore 3D maths at all.
- **Effort:** large (engine work). **Innovation:** very high. **Risk:** hard to make clear by sound.

### F. Personal sound profile
A one minute calibration: which pitch range a student hears best, how fast they like the sweep, whether stereo works for them (one ear hearing loss). Every diagram then plays in their profile.
- **Why it matters:** sonification is not one size fits all. Small effort, real fairness.
- **Effort:** small. **Innovation:** medium.

### G. "Hear this diagram" for any website (open standard)
Publish Tactile JSON as an open standard with a read API and a small embed button. Any textbook publisher or school site can add "hear this diagram" next to an image.
- **Why it matters:** turns Unseen from one app into a platform others build on. Strong long term story.
- **Effort:** medium. **Innovation:** high (strategic).

### H. Accessible tests and exams
A teacher builds a short test from curriculum questions. The student answers by sound and voice, the server grades, extra time is built in, and the teacher sees results.
- **Why it matters:** exams are where blind students are hurt most.
- **Builds on:** server graded practice and mastery.
- **Effort:** medium. **Innovation:** medium.

## 5. Scoring the ideas

Scored 1 to 5. "Depth" means how much the idea deepens the core loop instead of adding breadth.

| Idea | Innovation | Impact for students | Effort (5 = easy) | Depth | Total |
|---|---|---|---|---|---|
| A. Ask the diagram | 5 | 5 | 3 | 5 | **18** |
| B. Draw by ear | 5 | 5 | 3 | 5 | **18** |
| C. Curve fit repair | 3 | 4 | 4 | 4 | **15** |
| F. Personal sound profile | 3 | 4 | 5 | 3 | **15** |
| G. Open standard and embed | 4 | 4 | 3 | 2 | 13 |
| H. Accessible tests | 3 | 4 | 3 | 3 | 13 |
| D. Page to lesson | 4 | 5 | 1 | 3 | 13 |
| E. 3D surfaces | 5 | 3 | 1 | 2 | 11 |

## 6. My recommendation

First build **the assistant (section 0)**. It makes the product simple and puts every feature behind one voice. Idea **A (ask the diagram)** becomes its `ask_diagram` tool, so it is part of the first step.

After the assistant works well, add the rest as new tools in this order: **C** (curve fit, more exact photos), **B** (draw by ear), **F** (personal sound profile). D, E, G and H wait until after the hackathon.

## 7. Roadmap (Now, Next, Later)

### Now: 2026-12-10 to 2026-12-22 (the assistant)
| Step | Status |
|---|---|
| 1. Tool list in one file, each tool calling an existing feature | Done (2026-12-10) |
| 2. `POST /api/assistant`: guardrail, model picks one tool, our code runs it, short spoken reply | Done (2026-12-10), not yet on preview |
| 3. `ask_diagram`: exact answers for functions, circuits and shapes | Not started |
| 4. Personal memory in the browser (settings, level, recent topics), sent as a short summary | Not started |
| 5. Test set: 100 sample sentences with the right tool, scored like the golden set | Not started |
| 6. Deploy to preview, live check, API_HANDOFF for the UI teammate | Not started |

### Next: 2026-12-23 to 2027-01-05
| Step | Status |
|---|---|
| C. Curve fit repair as part of `open_photo` | Not started |
| B. Draw by ear as a `build` tool | Not started |
| F. Personal sound profile as part of `settings` | Not started |

### Later: after the hackathon
D. Page to lesson (old M5), E. 3D surfaces, G. Open standard and embed, H. Accessible exams, offline mode, Urdu speech, LTI, Braille displays.

## 8. Riskiest assumptions

| Assumption | Cheapest test |
|---|---|
| The model picks the right tool from a spoken sentence | 100 sample sentences with known tools, scored before launch |
| Answers stay fast enough to feel like a conversation | Measure p50 and p95 per turn on preview; simple commands skip the model |
| The model can turn a question into the right exact calculation | 50 questions with known answers for `ask_diagram` |

## 9. Decisions needed from the user

1. Build the assistant (section 0) first, as described?
2. Is the tool list in section 0 right? Anything to add or remove?
3. Pause M5 (page to lesson) until after the hackathon?
