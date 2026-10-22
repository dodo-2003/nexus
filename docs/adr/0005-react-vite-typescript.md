# ADR 0005: React 18 + Vite + TypeScript + Tailwind + shadcn/ui for the web UI

**Status:** accepted (2026-10-22, with the team)

## Context

The UI has ten pages, live job progress, charts, and must be readable and editable by students
who have never seen the repo. It will later be wrapped in a desktop shell (Tauri).

## Decision

React 18 with Vite and strict TypeScript; Tailwind CSS; shadcn/ui components copied into the
repo; Recharts for charts; TanStack Query for data; React Router; `openapi-typescript` for
types generated from the backend.

## Consequences

- Largest familiarity pool among students; instant reloads; a plain static build that Cloudflare
  Pages and Tauri both serve.
- shadcn components are ordinary TSX files in `src/components/ui/`, so anyone can read and edit
  them; nothing is a black box.
- Rejected: Next.js and SvelteKit (server rendering not needed, the API is Python); HTMX (harder
  to do live charts); MUI/Ant (black-box component libraries); Redux (not enough state).
- Cost: React 18 rather than 19 because the decision was taken with the team and the ecosystem
  is settled there; upgrading later is a one-line change.
