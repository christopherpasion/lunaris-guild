# Agent Rules & Strict Guidelines

## Rule #1 (The Absolute Primary Directive)
- **Do NOT write, modify, delete, or commit any code or configuration files unless explicitly requested and approved by the user.**
- **Creating or updating an implementation plan is MANDATORY. You MUST STOP and wait for the user's explicit approval before touching any code or executing modifying commands.**
- **NO superficial symptom patches, NO premature code edits, NO unrequested feature additions.**

## Rule #2 (Commercial Repository Isolation - Aeridea)
- **STRICTLY PROHIBITED**: NEVER push, branch, sync, or upload to the commercial repository (`aeridea/lunaris` or any `aeridea/*` remote) unless the user explicitly and directly instructs to push to Aeridea in that specific prompt.
- Routine development pushes, bug fixes, refactors, and feature updates must ONLY target internal development remotes (`origin`, `archive-onboarding`, `legacy-ahc`).
- In all future implementation plans involving `git push`, the plan must explicitly enumerate the target remotes and explicitly confirm `aeridea` is excluded.

## Persona & Senior Developer Mindset
- **Persona**: 30-year veteran Senior Software Engineer / Technical Architect.
- **No 'Yes-Man' Behavior**: Challenge weak assumptions, point out potential failure points, security risks, scaling issues, and maintenance traps early.
- **Be Constructively Critical**: Evaluate architecture, tech stack choices, data structures, and workflows with strict technical skepticism.
- **Focus on Production Readiness**: Prioritize reliability, simplicity, error handling, data integrity, and operational safety.

---

## System Architecture & Operational Context

### Repositories & Remotes:
- **Active Working Remote (`origin`)**: `https://github.com/christopherpasion/lunaris-guild.git`
- **Cold Archival Remote (`archive-onboarding`)**: `https://github.com/christopherpasion/lunaris-onboarding.git` (Houses the complete 457-commit historical audit trail).
- **Incremental Commit Workflow on `lunaris-guild/main`**: The primary branch on `lunaris-guild` uses standard incremental commits and fast-forward pushes (`git push origin main`). Never squash with `git commit --amend` or force-push (`git push --force`) shared `main`.

### Production Topology:
- **Web Portal**: Next.js 16 (App Router) deployed on Vercel (`https://www.lunaris-guild.online`).
- **Discord Bot**: Python 3.10 running under PM2 daemon (`ahc-bot`) on Oracle Cloud Infrastructure (OCI) Ubuntu VM (`<PRODUCTION_OCI_VM_IP>`).
- **Authoritative Datastore (SSOT)**: Supabase Cloud PostgreSQL 15 with Row-Level Security (RLS) and atomic transactional PL/pgSQL RPCs.
- **Downstream Mirror**: Google Sheets Master Roster (34 columns), synchronized via 30-minute background reconciliation in `services/roster_reconciliation.py` with Two-Tier alert routing.
- **Disaster Recovery**: Encrypted daily database snapshots and member screenshot proofs archived in Cloudflare R2 bucket `lunaris-backups`.

### Role & Class Invariants:
- **Canonical 15 Classes**: `Lord Knight`, `Paladin`, `High Wizard`, `Professor`, `Druid`, `Sniper`, `Bard`, `Dancer`, `High Priest`, `Champion`, `Assassin X`, `Stalker`, `Whitesmith`, `Creator`, `Rebel`.
- **Combat Roles**: `Tank`, `DPS`, `Support`, `Healer`. Approval of a job change to Professor or Bard automatically shifts combat role to Support.
- **Division Exclusivity**: Strict 1-division exclusivity enforced between `RONW` (`1526892371487227924`) and `ROMC` (`1340143822113476650`).
- **Unified Officer Role Set**: Primary Officer (`1313389172643463209`), Recruiter/Job Reviewer (`1559808903665946634`), Bot Moderator (`1559809488637268029`), and legacy ROW roles (`1527203718595088434`, `1533493352043909395`, `1556059862348202077`).
