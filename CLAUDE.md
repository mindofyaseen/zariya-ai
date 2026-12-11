# Unseen: guide for coding agents

Unseen turns any browser into a hardware-free spatial audio, haptic, Braille and 3D relief STEM lab for blind and low-vision students, where blind students and sighted teachers work together. Built for the AWS "Amplify Your Ideas" hackathon (#social-good, due 2027-01-15) and designed to grow into a full product.

## Read first

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): system design and AWS architecture
- [docs/TACTILE_SCHEMA.md](docs/TACTILE_SCHEMA.md): the data contract everything speaks
- [docs/DECISIONS.md](docs/DECISIONS.md): why things are the way they are
- [docs/FEATURES.md](docs/FEATURES.md): feature list, tiers and status
- [docs/API_HANDOFF.md](docs/API_HANDOFF.md): frontend ownership, imports and accessibility contract
- [docs/PARTNER_CONTEXT.md](docs/PARTNER_CONTEXT.md): partner onboarding, current verified state and collaboration boundaries
- [docs/product/PRODUCT_REVIEW.md](docs/product/PRODUCT_REVIEW.md): product direction (single voice assistant) and open decisions
- [docs/WELL_ARCHITECTED.md](docs/WELL_ARCHITECTED.md): review log and tracked findings WA-1 to WA-4

## Repo layout

```
(repo root)          Next.js app and Amplify Gen 3 app root: amplify.jsonc, migrations/
app/(site)/          UI pages (frontend team)
app/api/             route handlers (core team)
server/              server-only logic: db, health, ai, verify, realtime, media, guard (core team)
components/ scenes/ shaders/ styles/   frontend team
packages/
  tactile-schema/    Zod schema + JSON Schema for Tactile JSON
  engine/            headless sonification, haptics, navigation, speech
  braille/           UEB and Nemeth translation, tactile page layout, SVG and PDF
  relief/            STL relief export
  sdk/               typed client for API and realtime
infra/               CloudFormation for S3, AppSync Events, IAM, Scheduler, Budgets
tools/
  persona-sim/       Blind Persona Simulator
  eval/              golden diagram set and scoring
docs/
```

## Stack

TypeScript monorepo (npm workspaces). Next.js on AWS Amplify Gen 3 (`aws amplifygen3`), Postgres with RLS, Better Auth, Data API. Amazon Bedrock, AWS AppSync Events, Amazon Polly, Amazon S3, EventBridge Scheduler. Frontend: Three.js, WebGL, GLSL.

## Commands

- `npm run check`: typecheck, lint and unit tests (CI runs these plus `npm run build`)
- `aws amplifygen3 deploy`: deploy to `preview` (never `-e production` without a human yes)
- `aws cloudformation deploy --template-file infra/environment.yaml ...`: per-environment role and bucket

## Rules

- Load the matching Agent Toolkit skill before AWS work (`aws-amplify`, `amazon-bedrock`, `aws-serverless` and others). Never guess AWS commands or limits.
- Never mix Amplify Gen 2 (`npx ampx`) and Gen 3 (`aws amplifygen3`) commands.
- Every table: grants, RLS and policies in its migration. Never edit an applied migration.
- Secrets only through `aws amplifygen3 var set --secret`. Never in code, `NEXT_PUBLIC_*` or committed files.
- Always set `maxTokens` on Bedrock calls. Validate all model output with the Tactile schema.
- Server routes must finish well under 60 seconds.
- Ask a human before: production deploys, `git push`, deleting data or AWS resources, `local reset`.
- Audio must carry every feature alone. Never make a task depend on vision or vibration.
- Docs and code comments in clear English. No em dashes, no en dashes and no Oxford commas.
- When the API or packages change, update `docs/API_HANDOFF.md` in the same change.
- At the end of every major phase and every infra or backend milestone, load the `aws-well-architected-review` skill and run a full review (6 pillars plus the GenAI Lens). Repeat until every pillar scores 5 of 5. Verify the open findings in `docs/WELL_ARCHITECTED.md` (WA-1 classroom channel isolation, WA-2 prompt injection on extraction text, WA-3 model fallback, WA-4 structured AI logs) before closing a phase.
