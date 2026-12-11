# Partner and AI Agent Onboarding Context

This file gives a project partner and their coding agent (such as Claude Code) the exact current state of Unseen, what is already built, what is temporary, and how to collaborate safely without breaking the core system.

## 1. Current snapshot (verified 2026-12-11)

- **Main repository:** `mindofyaseen/unseen` (branch `main`). A temporary copy was also shared on `mindofyaseen/zariya-ai` (branch `unseen`).
- **Verification status:** `npm run check` (`next typegen && tsc --noEmit`, `eslint` and `vitest run`) passes locally with **44 test files and 385 tests** passing. No AWS credentials are required to run `npm run check`.
- **On Windows PowerShell:** if `npm` is blocked by execution policy, use `npm.cmd run check`.

## 2. What is already built vs what is temporary

- **Production-ready headless core (`packages/*`):**
  - `@unseen/tactile-schema`: Tactile JSON v1 Zod schema, TypeScript types and fixtures.
  - `@unseen/engine`: spatial audio sonification, haptics with fallbacks, landmark navigation, keyboard/voice grammar, equation/circuit/polygon solvers, curve-fit repair, `askdiagram`, `build` (Draw by ear), `surface` (3D surface walking), Urdu speech and offline mode.
  - `@unseen/braille`: UEB and Nemeth math translation, tactile page layout, 8-dot Braille line, SVG and PDF export.
  - `@unseen/relief`: client-side binary STL 3D relief export.
  - `@unseen/curriculum`: 50 hand-built STEM topics, hint ladder, mastery tracking and timed accessible exams.
- **Server and AWS backend (`app/api/`, `server/`, `migrations/`, `infra/`):**
  - Next.js route handlers backed by Amplify Gen 3 Postgres (RLS on every table), Better Auth, S3 presigned uploads, Amazon Bedrock (`Qwen3-VL` + `Nova 2 Lite` fallback + Bedrock Guardrails), Amazon Polly, AWS AppSync Events (live classroom), EventBridge Scheduler and LTI 1.3 launch.
  - Single voice/text assistant entry point: `POST /api/assistant` ([app/api/assistant/route.ts](../app/api/assistant/route.ts) and [server/ai/assistant.ts](../server/ai/assistant.ts)).
- **Temporary preview UI (`app/page.tsx`, `app/_preview/`, `app/reference/`):**
  - The current UI is a functional reference client so every backend feature can be tested end to end.
  - The flagship 3D/visual UI (Three.js, WebGL, GLSL) replaces `app/page.tsx` and `app/_preview/` following [API_HANDOFF.md](API_HANDOFF.md).

## 3. Product direction and open decisions

Read [docs/product/PRODUCT_REVIEW.md](product/PRODUCT_REVIEW.md) before proposing new features. The core product risk is **breadth over depth** (~50 backend features behind many menus). The proposed direction is:

1. **One personal assistant (`POST /api/assistant`):** hide all tools behind natural voice/text conversation, with numbers always computed by `@unseen/engine` rather than guessed by an LLM.
2. **Deepen the core loop:** `ask_diagram` (exact computed Q&A), curve-fit repair for photos, `draw by ear` and personal sound profiles.
3. **Open items needing work:** deploy and test `POST /api/assistant` on `preview`, build the `ask_diagram` tool and 100-sentence assistant eval, build the UI page for accessible tests (`F47`), and run real user testing (including Urdu speech).

## 4. Boundaries for partner and Claude collaboration

Follow [API_HANDOFF.md](API_HANDOFF.md) strictly:

- **Frontend owns:** `app/(site)/**`, `components/**`, `scenes/**`, `shaders/**`, `styles/**`, `public/assets/**`.
- **Core owns (do not edit without coordinating):** `app/api/**`, `server/**`, `packages/**`, `migrations/**`, `infra/**`, `amplify.jsonc`, `next.config.ts`, `app/layout.tsx`.
- **Import, never copy:** always import from `@unseen/tactile-schema`, `@unseen/engine`, `@unseen/braille`, `@unseen/relief`, `@unseen/curriculum` and `@unseen/sdk`.
- **Accessibility rule:** audio must carry every feature alone. Never require vision or device vibration.
- **Security and secrets:** never commit `.secrets/`, `.env*`, `amplify.local.json` or `aws-well-architected-review-*`. Ask a human before `git push` or production deploys.
- **Style rule:** clear English in docs and comments, with no em dashes, no en dashes and no Oxford commas.

## 5. Recommended reading order for Claude

1. [CLAUDE.md](../CLAUDE.md)
2. This file (`docs/PARTNER_CONTEXT.md`)
3. [docs/product/PRODUCT_REVIEW.md](product/PRODUCT_REVIEW.md)
4. [docs/API_HANDOFF.md](API_HANDOFF.md)
5. [docs/ARCHITECTURE.md](ARCHITECTURE.md) and [docs/TACTILE_SCHEMA.md](TACTILE_SCHEMA.md)
6. Working UI example: `app/reference/challenge/ChallengeClient.tsx`
