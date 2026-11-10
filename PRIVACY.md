# Privacy Policy for Lunaris Command Center & Discord Bot

**Effective Date:** March 1, 2026 (Updated: October 31, 2026)

Your privacy is important to us. This Privacy Policy explains what information we collect, how it is used, how data is stored, and what options you have regarding your data when using the **Lunaris Command Center & Discord Bot** platform (comprising the Discord Bot and Next.js Web Portal).

---

## 1. Information We Collect

When you apply to the guild, interact with the Discord bot, or access the web portal, we collect the following categories of data:
- **Discord Account Information**: Discord User ID (snowflake), Username, Global Display Name, Avatar URL, and Server Role assignments.
- **In-Game Character Profile Data**: In-Game Name (IGN), Current Character Class, Alternate Class, In-Game Title, Combat Stats (HP, ATK, DEF, MDEF, DMG Bonus), Gear Rating, Equipment Enhancement Levels, and Job Change History.
- **Guild Activity & Event Data**: Raid and War of Emperium (WoE) attendance records, Leave of Absence (LOA) requests, voice channel audit logs, and Guild Auction bids, priority points, and item awards.
- **Uploaded Screenshots**: Character stat screens, enhance screens, and guild member roster screenshots submitted for verification or automated optical character recognition (OCR) scanning.
- **Web Portal Authentication Data**: Portal credentials (usernames, hashed passwords using bcrypt, and temporary one-time PINs). Plaintext passwords are never stored.

---

## 2. How We Use Your Information

We use the collected information strictly for legitimate guild operational purposes:
- Verifying guild admission criteria and gear requirements.
- Organizing Guild vs Guild (GvG) squads, tactical party rosters, and raid lineups.
- Tracking attendance and participation for guild events.
- Maintaining the guild auction ledger and priority queue.
- Authenticating guild members and enforcing role-based access control (RBAC) on the Lunaris Web Portal.
- Exporting active roster summaries to Google Sheets for officer coordination.

**We NEVER sell, trade, rent, or share your data with external third-party advertisers or commercial entities.**

---

## 3. Data Storage, Architecture & Visibility Boundaries

### A. Storage Architecture
- **Cloud Infrastructure**: Primary shared guild records (members, rosters, attendance records, auction transactions, portal accounts, audit logs) are stored in cloud database infrastructure (Supabase PostgreSQL).
- **Local Host Database**: Ephemeral runtime state, voice channel tracking, and bot operational caches are maintained in a local SQLite database (`onboarding.db`) on the host server.
- **Uploaded Files**: Uploaded screenshot images are stored on host server persistent volumes for processing.

### B. Visibility & Access Boundaries
- **Public Roster Information**: General guild roster views (IGN, character class, rank, status, and team assignment) and class benchmark targets are accessible to portal visitors to display active guild lineups.
- **Authenticated Member Self-Service**: Authenticated guild members can view their personal profile, submit absence notifications, request job changes, and review their own auction requests.
- **Officer Administrative Access**: Administrative operations (member creation, deletion, manual stat edits, roster restructuring, auction item awards, and security audit logs) are restricted to authorized Guild Officers verified via Discord role validation.

---

## 4. Third-Party Services & Subprocessors

The platform integrates with the following external services:
- **Discord API (Discord Inc.)**: Identity authentication via OAuth2, guild membership verification, role validation, and bot slash command interactions. Subject to Discord's Terms of Service and Privacy Policy.
- **Supabase (Supabase Inc.)**: Cloud PostgreSQL database hosting and backend storage services.
- **Google Cloud / Gemini Vision API (Google LLC)**: Character profile screenshots and attendance images are transmitted to Google's Gemini Multimodal Vision API solely for automated text and numerical stat extraction (OCR). Screenshot data transmitted to Google is processed under Google Cloud API terms; members should avoid including non-game or sensitive personal information in uploaded screenshots.
- **Google Sheets API (Google LLC)**: Roster, attendance, and auction records are exported to authorized Google Sheets managed by Guild Officers.

---

## 5. Data Retention, Server Departure & Deletion Rights

### A. Departure from the Discord Server & Bot State Handling
- **When Bot is Active**: When a member leaves or is removed from the Lunaris Discord server, the bot's removal listener (`on_member_remove`) automatically unbinds the user's active Discord-to-IGN mapping, marks the member record as `'Inactive'`, cancels pending Leave of Absence requests, and logs the departure.
- **When Bot is Offline / Missed Events**: If the Discord bot is offline during a member's departure, local SQLite mappings and cloud database status are not updated automatically. However, **web portal access is evaluated independently against live Discord REST API membership** on every authentication attempt and session revalidation (`checkDiscordGuildMembership`). Departed members are denied access (`not_in_guild`) immediately, regardless of bot online status.
- **Non-Automatic Deletion**: Member departure does NOT automatically purge or delete personal data, historical raid attendance records, or auction ledgers; records are retained for historical audit continuity and guild statistics.

### B. Member Deletion Requests & Scope of Erasure
- **Requesting Deletion**: Any member may request permanent deletion of their profile and personal records by opening a support ticket in the Discord server or contacting a Guild Officer directly.
- **Officer Deletion Execution (`delete_member_atomic`)**: A Guild Officer processes the deletion request via the Officer Portal, which executes the atomic stored procedure `delete_member_atomic` on the cloud PostgreSQL database:
  - **Deleted**: The primary member record (`public.members`) is permanently removed, cascading to delete personal stat records (`public.member_stats`), individual attendance logs (`public.attendance`), and auction bid allocations (`public.allocations`).
  - **Vacated**: Any currently assigned roster positions (`public.roster_slots`) are vacated (`member_id = NULL`).
  - **Retained for Operational Integrity**:
    1. *Audit Logs*: An immutable entry is written to `public.audit_logs` recording the deletion action (`MEMBER_DELETED`), acting officer, target IGN, and timestamp to preserve administrative accountability.
    2. *Queue History*: Historical auction queue entries (`public.auction_requests`) keyed by IGN are retained unless separately pruned.
    3. *Local Bot & External Sheets*: Local host SQLite records (`onboarding.db` ticket applications) and external Google Sheets rows are not automatically purged by the cloud RPC; complete erasure across all operational stores requires manual operator administration.
- **Operator Policy & Statutory Compliance Limitations**: Automated data lifecycle pruning, long-term archival schedules, and jurisdiction-specific statutory erasure timelines (e.g., GDPR/CCPA right-to-be-forgotten compliance) require formal operator and guild leadership policy establishment and manual administrative execution.

---

## 6. Security Measures

- Passwords stored in the database are hashed using bcrypt with salt rounds.
- Web portal authentication tokens are signed cryptographically with HMAC-SHA256 and subject to session revocation checks.
- Sensitive operational keys, database credentials, and bot tokens are maintained in server environment variables and excluded from public version control.

---

## 7. Contact Us

For any privacy concerns, data inspection requests, or deletion requests, please open a support ticket in the `#help` / `#tickets` channel or contact a Guild Officer / Administrator directly in the Lunaris Discord server.
