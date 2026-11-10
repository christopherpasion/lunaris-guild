-- =============================================================================
-- Migration 19 (PROPOSAL ONLY - DO NOT EXECUTE WITHOUT OPERATOR APPROVAL)
-- Purpose: One-time backfill of public.guild_roster_slots for LUNARIS
-- Mapping source: Master Roster Google Sheet 'DB' Tab (Rows 2..151)
-- Matches: 149 Active members mapped to their exact historical sheet rows
-- Preserves: Slot 78 (Row 79, Spade) as VACANT (member_id = NULL)
-- =============================================================================

BEGIN;

-- Lock roster slots table during backfill
SELECT pg_advisory_xact_lock(hashtext('roster_slot_0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'));

-- Update slot assignments for primary guild (0ffee6ae-2ae3-49bf-a826-bd6844e04cf0)

-- 1. Ensure slot_state column exists with valid check constraint
ALTER TABLE public.guild_roster_slots 
ADD COLUMN IF NOT EXISTS slot_state TEXT NOT NULL DEFAULT 'AVAILABLE' 
CHECK (slot_state IN ('AVAILABLE', 'OCCUPIED', 'PENDING_ARCHIVE', 'CONTESTED'));

CREATE INDEX IF NOT EXISTS idx_guild_roster_slots_state 
ON public.guild_roster_slots (guild_id, slot_state);

-- Explicitly lock Slot 78 (Sheet Row 79) as CONTESTED for inactive member Spade
UPDATE public.guild_roster_slots
SET member_id = NULL,
    slot_state = 'CONTESTED',
    assigned_at = now(),
    updated_at = now(),
    notes = 'CONTESTED: Physically occupied by legacy member Spade (Row 79); locked until archival is authorized'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 78
  AND sheet_row = 79;

UPDATE public.guild_roster_slots
SET member_id = '34c7ebc5-fc4a-4928-8660-a39de75a86c0',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 2 (Kid)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 1
  AND sheet_row = 2;
UPDATE public.guild_roster_slots
SET member_id = '7acf082a-14f2-496a-af45-006663724f4b',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 3 (SSSSSSSSSSSSSS)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 2
  AND sheet_row = 3;
UPDATE public.guild_roster_slots
SET member_id = '73b368cf-8f44-4cfd-9fd6-87948614b2c7',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 4 (-Diogy-)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 3
  AND sheet_row = 4;
UPDATE public.guild_roster_slots
SET member_id = '345863a2-92d3-4408-9b92-d37f8bb0da7a',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 5 (KICMARS)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 4
  AND sheet_row = 5;
UPDATE public.guild_roster_slots
SET member_id = '49d47b87-0663-4b93-b745-709ace9f5f31',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 6 (Incenity)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 5
  AND sheet_row = 6;
UPDATE public.guild_roster_slots
SET member_id = '1629f694-8765-4848-9c84-f23b3e8bc08f',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 7 (Espi)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 6
  AND sheet_row = 7;
UPDATE public.guild_roster_slots
SET member_id = 'dadb16d9-9724-4c7e-a434-21bbdd5de15e',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 8 (Sheesshh)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 7
  AND sheet_row = 8;
UPDATE public.guild_roster_slots
SET member_id = 'ff1dbdeb-3222-4e0c-9ff0-7795d731208e',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 9 (PoiBear)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 8
  AND sheet_row = 9;
UPDATE public.guild_roster_slots
SET member_id = '0a7e4e52-d5f9-472f-a1f2-27e838ca7439',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 10 (Polaris)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 9
  AND sheet_row = 10;
UPDATE public.guild_roster_slots
SET member_id = 'c37afdad-5a6a-4748-b863-bd39953c9de1',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 11 (KhyeL)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 10
  AND sheet_row = 11;
UPDATE public.guild_roster_slots
SET member_id = '7c7df7b0-acef-4fd5-a7ba-9179e9c62612',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 12 (Eurasia)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 11
  AND sheet_row = 12;
UPDATE public.guild_roster_slots
SET member_id = '0f8083f8-c273-4df1-ab72-9f66cb68bf98',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 13 (Jujubee)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 12
  AND sheet_row = 13;
UPDATE public.guild_roster_slots
SET member_id = '10a7f790-ba19-4b42-a926-b2ba72f03bb2',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 14 (Janjalani)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 13
  AND sheet_row = 14;
UPDATE public.guild_roster_slots
SET member_id = '10801a3b-341d-4b75-9860-c78ff31af60f',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 15 (LimTm)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 14
  AND sheet_row = 15;
UPDATE public.guild_roster_slots
SET member_id = '67daf451-3126-49a4-9d5c-ed23657cdffa',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 16 (Tarobear)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 15
  AND sheet_row = 16;
UPDATE public.guild_roster_slots
SET member_id = 'ae2afefa-aeed-4b58-9e53-3f1963b57dfc',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 17 (SugarRoll)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 16
  AND sheet_row = 17;
UPDATE public.guild_roster_slots
SET member_id = '6ce4794a-9601-42c7-8443-f5c0f83c40da',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 18 (Basilio)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 17
  AND sheet_row = 18;
UPDATE public.guild_roster_slots
SET member_id = '0ad4bb5c-bebf-4437-a13b-62c700823da0',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 19 (Aeridea)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 18
  AND sheet_row = 19;
UPDATE public.guild_roster_slots
SET member_id = '94c25021-b1d5-4bbb-b660-9374894fa71b',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 20 (Illumina)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 19
  AND sheet_row = 20;
UPDATE public.guild_roster_slots
SET member_id = '6c0cf006-22c9-4fe1-9e14-f8d72722c448',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 21 (Senku)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 20
  AND sheet_row = 21;
UPDATE public.guild_roster_slots
SET member_id = '9f4b548a-6801-4087-9445-9ee65328103d',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 22 (Murderous)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 21
  AND sheet_row = 22;
UPDATE public.guild_roster_slots
SET member_id = 'fe18924d-1d63-4d1c-b4eb-054a3dd6311a',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 23 (Mae)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 22
  AND sheet_row = 23;
UPDATE public.guild_roster_slots
SET member_id = 'f5597857-02f1-4029-97cb-559ba7ceb9f2',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 24 (Ganzo)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 23
  AND sheet_row = 24;
UPDATE public.guild_roster_slots
SET member_id = '22b67dc3-dbef-44e7-bce7-47e7e9409837',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 25 (Yokishiro)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 24
  AND sheet_row = 25;
UPDATE public.guild_roster_slots
SET member_id = '3fad976e-ed84-4fd1-9220-5f948cf5ee71',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 26 (kype)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 25
  AND sheet_row = 26;
UPDATE public.guild_roster_slots
SET member_id = '37730551-91a6-4915-93dd-ad4edd825f5a',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 27 (t0pGunner)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 26
  AND sheet_row = 27;
UPDATE public.guild_roster_slots
SET member_id = 'f9bd8144-af4a-426e-b6ba-dd463ce340a8',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 28 (PawbloEscoBear)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 27
  AND sheet_row = 28;
UPDATE public.guild_roster_slots
SET member_id = 'c2ee2855-aeda-4393-a167-cd12ff2be1c2',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 29 (Zoltan)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 28
  AND sheet_row = 29;
UPDATE public.guild_roster_slots
SET member_id = '22e9cfe2-51b6-4bf2-8f7b-b07b7665352c',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 30 (KinkyGoat)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 29
  AND sheet_row = 30;
UPDATE public.guild_roster_slots
SET member_id = '8cffb3dd-7a51-4a6f-94b2-adc0fb2751ce',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 31 (Athena)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 30
  AND sheet_row = 31;
UPDATE public.guild_roster_slots
SET member_id = '4d95fdb8-e6e4-4674-b95a-9b90f0db05af',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 32 (Grood)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 31
  AND sheet_row = 32;
UPDATE public.guild_roster_slots
SET member_id = 'f37d2cb3-0acb-4590-b8b3-3db181274ceb',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 33 (PetWussy69)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 32
  AND sheet_row = 33;
UPDATE public.guild_roster_slots
SET member_id = '62cbaa24-2392-4978-afe5-6715d360e242',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 34 (aev)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 33
  AND sheet_row = 34;
UPDATE public.guild_roster_slots
SET member_id = '5741a4dd-bd99-4c90-9faf-50c69e0dd833',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 35 (Chouxcream)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 34
  AND sheet_row = 35;
UPDATE public.guild_roster_slots
SET member_id = '1944a3b2-d7ac-4853-ac6a-d525aac420b4',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 36 (BaldyTheEspi)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 35
  AND sheet_row = 36;
UPDATE public.guild_roster_slots
SET member_id = 'f19764ea-5d63-4e60-8703-c0d65e47cf67',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 37 (Elation)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 36
  AND sheet_row = 37;
UPDATE public.guild_roster_slots
SET member_id = '55d4524a-b33e-44fd-9251-cd78299dddeb',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 38 (Zet)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 37
  AND sheet_row = 38;
UPDATE public.guild_roster_slots
SET member_id = '1c096a67-c839-4b89-901b-4a1d7ae975d2',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 39 (Rainbow77)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 38
  AND sheet_row = 39;
UPDATE public.guild_roster_slots
SET member_id = 'af594cf0-0170-4eb5-98f9-5bcf7fe4699c',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 40 (Ez)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 39
  AND sheet_row = 40;
UPDATE public.guild_roster_slots
SET member_id = 'b99c39a8-d3ca-4668-a91b-e51bb9565001',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 41 (LunaBear)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 40
  AND sheet_row = 41;
UPDATE public.guild_roster_slots
SET member_id = 'befba538-6070-4bdd-afe2-799e99fcb4b9',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 42 (PRIMORDIAL)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 41
  AND sheet_row = 42;
UPDATE public.guild_roster_slots
SET member_id = '4bb5a198-5de3-45a0-a35b-9a553905df66',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 43 (Ktz)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 42
  AND sheet_row = 43;
UPDATE public.guild_roster_slots
SET member_id = 'c19e4553-948b-4bf2-8da7-a871abf31c30',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 44 (神Emiya)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 43
  AND sheet_row = 44;
UPDATE public.guild_roster_slots
SET member_id = '4e6b0fb1-d5bb-4d79-9a4d-ad1cea257252',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 45 (MeowieWowie)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 44
  AND sheet_row = 45;
UPDATE public.guild_roster_slots
SET member_id = '76b17033-a634-4532-8dba-35b4d83f425b',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 46 (Androstane)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 45
  AND sheet_row = 46;
UPDATE public.guild_roster_slots
SET member_id = 'caff2b98-9c2a-4af1-b818-53b359018d96',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 47 (chuv)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 46
  AND sheet_row = 47;
UPDATE public.guild_roster_slots
SET member_id = '730e91e8-f920-4bbd-a15b-3e06133f4244',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 48 (VyeRx)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 47
  AND sheet_row = 48;
UPDATE public.guild_roster_slots
SET member_id = '252fa1df-f207-4487-929d-0788f297f320',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 49 (ink2019)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 48
  AND sheet_row = 49;
UPDATE public.guild_roster_slots
SET member_id = 'e0a577fe-be19-4e96-95a0-c4f648653bfa',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 50 (vandiesel)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 49
  AND sheet_row = 50;
UPDATE public.guild_roster_slots
SET member_id = '4839640a-ee1f-459f-9af7-20982d985d1d',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 51 (Jayesp)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 50
  AND sheet_row = 51;
UPDATE public.guild_roster_slots
SET member_id = '06576ee1-bf47-4aa9-8533-8edf95164481',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 52 (Jollsky)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 51
  AND sheet_row = 52;
UPDATE public.guild_roster_slots
SET member_id = '12cccecc-1dd5-4096-a843-03176f05bb4a',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 53 (Rembert)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 52
  AND sheet_row = 53;
UPDATE public.guild_roster_slots
SET member_id = '42e09b18-d424-4652-a7e3-cc15eea8c8fc',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 54 (Benoor)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 53
  AND sheet_row = 54;
UPDATE public.guild_roster_slots
SET member_id = 'a3377180-2c72-4fe6-b1ba-9a45e95705f2',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 55 (Durin)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 54
  AND sheet_row = 55;
UPDATE public.guild_roster_slots
SET member_id = '6b9b7b30-1f8d-43cd-8ba8-6c116de45af1',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 56 (dems)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 55
  AND sheet_row = 56;
UPDATE public.guild_roster_slots
SET member_id = 'ee22bcce-882b-4e3a-9274-254511fdcb75',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 57 (Tey)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 56
  AND sheet_row = 57;
UPDATE public.guild_roster_slots
SET member_id = 'afa76905-f572-4bb7-96a3-c0ad54a500b3',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 58 (Koreanimport)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 57
  AND sheet_row = 58;
UPDATE public.guild_roster_slots
SET member_id = '14036248-9484-43ef-94ff-50518129bca3',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 59 (Paladin)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 58
  AND sheet_row = 59;
UPDATE public.guild_roster_slots
SET member_id = 'fbe3f2fd-8b8e-49df-8a35-d3272823ddea',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 60 (么 docG)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 59
  AND sheet_row = 60;
UPDATE public.guild_roster_slots
SET member_id = 'db448fe2-0b14-4f2d-9e72-01b35eff622b',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 61 (JulsV)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 60
  AND sheet_row = 61;
UPDATE public.guild_roster_slots
SET member_id = 'ce622358-81a6-4185-85ff-020bf5ece5f1',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 62 (BBGBear)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 61
  AND sheet_row = 62;
UPDATE public.guild_roster_slots
SET member_id = 'afb79ed4-67f4-4d63-9afa-51daa8c645f2',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 63 (MEW)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 62
  AND sheet_row = 63;
UPDATE public.guild_roster_slots
SET member_id = '5ba0ee1a-da2e-49f6-bf88-494550f653a0',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 64 (blair)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 63
  AND sheet_row = 64;
UPDATE public.guild_roster_slots
SET member_id = '89f5f472-5334-4ec8-b1c3-1257319eea49',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 65 (CutieMage)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 64
  AND sheet_row = 65;
UPDATE public.guild_roster_slots
SET member_id = '7565cbdd-cd27-484c-8da5-6bae95691802',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 66 (Oinkie)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 65
  AND sheet_row = 66;
UPDATE public.guild_roster_slots
SET member_id = '2d9b2c86-0105-4175-9477-302691bec18f',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 67 (薩綺Sacchi)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 66
  AND sheet_row = 67;
UPDATE public.guild_roster_slots
SET member_id = 'c35505d5-588f-43db-a8d7-9a1305c292c8',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 68 (シPako)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 67
  AND sheet_row = 68;
UPDATE public.guild_roster_slots
SET member_id = 'fd08a0a8-dcbb-48ee-985c-f60c3ea33552',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 69 (MiTZuHa)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 68
  AND sheet_row = 69;
UPDATE public.guild_roster_slots
SET member_id = '84ddb668-d85c-42d4-a509-775a302afae8',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 70 (Mikatsu)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 69
  AND sheet_row = 70;
UPDATE public.guild_roster_slots
SET member_id = '7b15bc5b-99ed-4227-976a-4ea9764c588f',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 71 (Zeca)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 70
  AND sheet_row = 71;
UPDATE public.guild_roster_slots
SET member_id = '6fe1fd10-2d70-4bc5-b094-f4f108f6d1d0',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 72 (MargaretaSorin)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 71
  AND sheet_row = 72;
UPDATE public.guild_roster_slots
SET member_id = '84aa39a4-1898-4bbb-a6b3-be4137674bca',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 73 ([SSR]-Noor)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 72
  AND sheet_row = 73;
UPDATE public.guild_roster_slots
SET member_id = '8e49c43d-a852-4d05-a16a-88e497ac02e8',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 74 (Poshywap)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 73
  AND sheet_row = 74;
UPDATE public.guild_roster_slots
SET member_id = '19b667e6-0b1e-46fa-8fdb-96c5b64b3bfd',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 75 (xTrey)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 74
  AND sheet_row = 75;
UPDATE public.guild_roster_slots
SET member_id = 'e0dffc36-f683-437f-abab-72a064dda8c5',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 76 (FukikoMikoto)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 75
  AND sheet_row = 76;
UPDATE public.guild_roster_slots
SET member_id = 'b96d08e9-457a-47f9-b8cf-ab73180cf84f',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 77 (Kirbyyy)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 76
  AND sheet_row = 77;
UPDATE public.guild_roster_slots
SET member_id = 'f46bd13e-dd0a-4237-acf5-c7122d90602d',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 78 (MoshieBear)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 77
  AND sheet_row = 78;
UPDATE public.guild_roster_slots
SET member_id = '4dbe1a98-210b-4a4c-aa47-1aa898db5a7d',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 80 (xtile)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 79
  AND sheet_row = 80;
UPDATE public.guild_roster_slots
SET member_id = '2ab1b7fd-3790-4bea-8cf1-d1c2dc47dac0',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 81 (Arjon)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 80
  AND sheet_row = 81;
UPDATE public.guild_roster_slots
SET member_id = 'abbd03a1-a955-4026-b06d-49bad223a906',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 82 (gageru)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 81
  AND sheet_row = 82;
UPDATE public.guild_roster_slots
SET member_id = 'f338ea36-49c3-4824-9b79-78cf434330a5',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 83 (PutTANKinaNew)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 82
  AND sheet_row = 83;
UPDATE public.guild_roster_slots
SET member_id = '1b91cf3a-4a65-416b-9404-d6681de82f9b',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 84 (Jabowskie)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 83
  AND sheet_row = 84;
UPDATE public.guild_roster_slots
SET member_id = 'e11719b9-d073-4272-8dd1-8460b33d9069',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 85 (Magzy)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 84
  AND sheet_row = 85;
UPDATE public.guild_roster_slots
SET member_id = '1f6fa65f-9116-4830-9e20-1323c2bfab89',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 86 (Kai-Cenat)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 85
  AND sheet_row = 86;
UPDATE public.guild_roster_slots
SET member_id = 'ac93120d-2f38-4559-90ac-39739438ea7e',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 87 (JIA)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 86
  AND sheet_row = 87;
UPDATE public.guild_roster_slots
SET member_id = 'adc3c1db-c1ba-44b7-ab45-9e67f5eedcee',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 88 (PATS)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 87
  AND sheet_row = 88;
UPDATE public.guild_roster_slots
SET member_id = '287faf97-6b76-437d-8725-6249962f16dd',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 89 (Heizmiringhoy)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 88
  AND sheet_row = 89;
UPDATE public.guild_roster_slots
SET member_id = '20424f49-4152-4e09-b242-bf11c86e80e6',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 90 (Timocci)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 89
  AND sheet_row = 90;
UPDATE public.guild_roster_slots
SET member_id = '61f9febd-e609-4ad3-ae4d-854d8aba3a48',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 91 (Cunnilingus)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 90
  AND sheet_row = 91;
UPDATE public.guild_roster_slots
SET member_id = 'a4efbfad-5c72-4514-b0f1-92a1f28387e3',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 92 (FishTea吉)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 91
  AND sheet_row = 92;
UPDATE public.guild_roster_slots
SET member_id = '2be84492-0525-4e65-aabc-a5097c68510c',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 93 (Ciel)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 92
  AND sheet_row = 93;
UPDATE public.guild_roster_slots
SET member_id = '4f2391f3-20a2-4046-be8e-90cd2ff8b0a1',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 94 (Jesteezy)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 93
  AND sheet_row = 94;
UPDATE public.guild_roster_slots
SET member_id = '0a222639-cf37-469e-aa4a-09a7759eb1a8',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 95 (ADHS)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 94
  AND sheet_row = 95;
UPDATE public.guild_roster_slots
SET member_id = '531710e6-3e9f-4551-b128-3ddcfd841d32',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 96 (Oli)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 95
  AND sheet_row = 96;
UPDATE public.guild_roster_slots
SET member_id = 'c7ff90d2-0f79-40af-a5e6-ce58549627af',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 97 ([SSR]-VLAD)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 96
  AND sheet_row = 97;
UPDATE public.guild_roster_slots
SET member_id = 'aa598bb0-1395-47ed-a05c-d573b275b889',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 98 (xKian)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 97
  AND sheet_row = 98;
UPDATE public.guild_roster_slots
SET member_id = '38820015-c358-41d8-8e4a-d2bf55b12652',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 99 (Kyden)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 98
  AND sheet_row = 99;
UPDATE public.guild_roster_slots
SET member_id = '891849f0-e2e2-4500-9c1d-11f177813e31',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 100 (arte)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 99
  AND sheet_row = 100;
UPDATE public.guild_roster_slots
SET member_id = 'e7b0d9dd-6d8a-4f0b-a664-c2699c3da321',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 101 (Pandapop)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 100
  AND sheet_row = 101;
UPDATE public.guild_roster_slots
SET member_id = '9e56af20-016b-473f-924f-980510625a2b',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 102 (Shijirou)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 101
  AND sheet_row = 102;
UPDATE public.guild_roster_slots
SET member_id = '47fc5991-ef6b-486b-8ed2-256a4156b7c1',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 103 (Korobii)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 102
  AND sheet_row = 103;
UPDATE public.guild_roster_slots
SET member_id = '108552e7-cb06-41a0-9b68-964e4d6629aa',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 104 (MjGrim)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 103
  AND sheet_row = 104;
UPDATE public.guild_roster_slots
SET member_id = 'de4dee64-465a-43a9-a09b-7ba2e35f9e39',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 105 (xGojouW)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 104
  AND sheet_row = 105;
UPDATE public.guild_roster_slots
SET member_id = 'ee70acad-9f73-4f8d-be8b-6ed32d7831a3',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 106 (Zagatto)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 105
  AND sheet_row = 106;
UPDATE public.guild_roster_slots
SET member_id = 'c86aa1c7-e7df-4313-8105-bb68b241e7aa',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 107 (Rickeddd)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 106
  AND sheet_row = 107;
UPDATE public.guild_roster_slots
SET member_id = '6e595af4-32a1-4267-8df9-1fca83b30134',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 108 (Joshii)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 107
  AND sheet_row = 108;
UPDATE public.guild_roster_slots
SET member_id = 'a3cfec0c-261e-4c0b-8703-3ca90a38bf1c',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 109 (XenGr)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 108
  AND sheet_row = 109;
UPDATE public.guild_roster_slots
SET member_id = '2a1c3f50-8fee-49cc-978a-03f39e24242d',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 110 (Aerith)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 109
  AND sheet_row = 110;
UPDATE public.guild_roster_slots
SET member_id = 'b6f8e5a2-8ca1-4ffa-94f3-b3d5dd4c56f2',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 111 (Husky)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 110
  AND sheet_row = 111;
UPDATE public.guild_roster_slots
SET member_id = '9b7a0bed-8912-4755-b718-bb93e9509fba',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 112 (ImuZak)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 111
  AND sheet_row = 112;
UPDATE public.guild_roster_slots
SET member_id = 'b4e8b96a-f809-4fde-be7f-4e2968a3893d',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 113 (Kavz)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 112
  AND sheet_row = 113;
UPDATE public.guild_roster_slots
SET member_id = 'edc45965-4c38-4810-a6f3-8b08a063687a',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 114 (Rambooo)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 113
  AND sheet_row = 114;
UPDATE public.guild_roster_slots
SET member_id = '2bc9fbe1-4348-4509-b971-9a3e7d3cbca7',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 115 (Ljei)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 114
  AND sheet_row = 115;
UPDATE public.guild_roster_slots
SET member_id = '34d9d082-cfa1-493c-99dc-b6d5c79141b5',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 116 (KuyaWapakelz)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 115
  AND sheet_row = 116;
UPDATE public.guild_roster_slots
SET member_id = '637e37ba-366a-4c0a-82de-98250e295502',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 117 (NeverEnough)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 116
  AND sheet_row = 117;
UPDATE public.guild_roster_slots
SET member_id = '50cb1a7a-2881-478f-90f2-0dd0062c8091',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 118 (MadrePhine03)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 117
  AND sheet_row = 118;
UPDATE public.guild_roster_slots
SET member_id = '41d037d5-a8d0-4f2e-a308-ac94eaeade50',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 119 (TagaLamas)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 118
  AND sheet_row = 119;
UPDATE public.guild_roster_slots
SET member_id = '7261cee7-8ea6-4dd9-aa0b-c16790e954bc',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 120 (Valentina)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 119
  AND sheet_row = 120;
UPDATE public.guild_roster_slots
SET member_id = 'c845361d-dd95-4d17-8723-e6bb15e7bebb',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 121 (IC0C0I)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 120
  AND sheet_row = 121;
UPDATE public.guild_roster_slots
SET member_id = 'f5fedcd6-8714-475f-bf86-5ff9ff78d30f',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 122 (ZFlunk)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 121
  AND sheet_row = 122;
UPDATE public.guild_roster_slots
SET member_id = '456a5f58-2755-4b16-8a42-34d2ba8542b6',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 123 (MarcoPogi)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 122
  AND sheet_row = 123;
UPDATE public.guild_roster_slots
SET member_id = 'ea47a97f-1d66-4dcc-8e90-72e9bc87845e',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 124 (Veritas)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 123
  AND sheet_row = 124;
UPDATE public.guild_roster_slots
SET member_id = '955e19be-72d5-45a7-873f-e685b5b7ff1e',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 125 ([SSR]-EZ2GET)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 124
  AND sheet_row = 125;
UPDATE public.guild_roster_slots
SET member_id = '7a825213-3b25-42a6-9b77-da581ff4ca67',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 126 ([GM] Adam)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 125
  AND sheet_row = 126;
UPDATE public.guild_roster_slots
SET member_id = '086c91ab-8f3e-4daa-9e3b-39aafc902781',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 127 ([SSR]Hard2GET)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 126
  AND sheet_row = 127;
UPDATE public.guild_roster_slots
SET member_id = '488b34f4-7d18-4413-8fa6-01836ddf171e',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 128 (Dash)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 127
  AND sheet_row = 128;
UPDATE public.guild_roster_slots
SET member_id = 'b7c9f1a4-f18c-4853-8917-98f64128c7f6',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 129 (Ririn)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 128
  AND sheet_row = 129;
UPDATE public.guild_roster_slots
SET member_id = 'b65d7450-3884-431c-acde-b5e5066bad7a',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 130 (HarOO)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 129
  AND sheet_row = 130;
UPDATE public.guild_roster_slots
SET member_id = '395c7b20-e5ff-4bc4-b94d-bcd0fa822872',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 131 (DUCK)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 130
  AND sheet_row = 131;
UPDATE public.guild_roster_slots
SET member_id = 'bb6a4c44-00ba-4896-9e0e-9cf0f77b2a8c',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 132 (Rooth)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 131
  AND sheet_row = 132;
UPDATE public.guild_roster_slots
SET member_id = '1d6dd31f-ff1d-41e5-b529-89955f4d1a0a',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 133 (FAARROOOUUUQKK)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 132
  AND sheet_row = 133;
UPDATE public.guild_roster_slots
SET member_id = '9614d5e4-47ec-42e2-9761-56dd679aef74',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 134 (Erika)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 133
  AND sheet_row = 134;
UPDATE public.guild_roster_slots
SET member_id = '67def4ec-3964-4886-beca-7f27080f40a1',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 135 ([SSR]-Bardagol)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 134
  AND sheet_row = 135;
UPDATE public.guild_roster_slots
SET member_id = '464a418e-4226-466b-abfd-ddba7c8edba0',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 136 (TotoyBrown)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 135
  AND sheet_row = 136;
UPDATE public.guild_roster_slots
SET member_id = '2d438325-e3fe-4056-9385-c2ed12e1abd0',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 137 (Mistee)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 136
  AND sheet_row = 137;
UPDATE public.guild_roster_slots
SET member_id = '1b3cfe0c-eccc-4e09-8d22-995ebfca14d6',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 138 (MoneyG)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 137
  AND sheet_row = 138;
UPDATE public.guild_roster_slots
SET member_id = '7a8c336c-8355-4574-80e1-1a1ae80fe10f',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 139 (How2PlayROW)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 138
  AND sheet_row = 139;
UPDATE public.guild_roster_slots
SET member_id = '4f3b8f69-a2b1-4abc-b88f-16dd44528ed2',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 140 (Saruman)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 139
  AND sheet_row = 140;
UPDATE public.guild_roster_slots
SET member_id = '3fbb08c7-2c3d-40d5-b67a-5e051455fb83',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 141 (AlphaSIG)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 140
  AND sheet_row = 141;
UPDATE public.guild_roster_slots
SET member_id = '2b313a50-7041-4414-a741-3cb4d2506875',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 142 (Edchelito)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 141
  AND sheet_row = 142;
UPDATE public.guild_roster_slots
SET member_id = '34da2050-9306-4701-a270-77a287222e3e',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 143 (Clevery)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 142
  AND sheet_row = 143;
UPDATE public.guild_roster_slots
SET member_id = 'bea01263-6501-48f2-84c1-3bba0f098cc7',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 144 (MARTES)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 143
  AND sheet_row = 144;
UPDATE public.guild_roster_slots
SET member_id = 'efd5596e-c2b2-4940-a9c2-c18eec98d9db',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 145 (MeeLay)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 144
  AND sheet_row = 145;
UPDATE public.guild_roster_slots
SET member_id = 'bbf794ba-c805-4a0c-9c4c-3161c799b17a',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 146 (Hygieia)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 145
  AND sheet_row = 146;
UPDATE public.guild_roster_slots
SET member_id = '6f86825a-6075-411b-9ae4-dc52f2bf3604',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 147 (SayMyName)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 146
  AND sheet_row = 147;
UPDATE public.guild_roster_slots
SET member_id = '74c14b57-c0ea-4511-af90-e9a6565e80f1',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 148 (Kzhy)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 147
  AND sheet_row = 148;
UPDATE public.guild_roster_slots
SET member_id = '77af3739-e9ff-4991-b789-dc670a06e3b0',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 149 (Bellingham)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 148
  AND sheet_row = 149;
UPDATE public.guild_roster_slots
SET member_id = 'bd63c37c-ec3c-4df1-9ab2-dda7af545caa',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 150 (erisgg)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 149
  AND sheet_row = 150;
UPDATE public.guild_roster_slots
SET member_id = '7fb9d702-3a1f-4338-9595-2a2f400b4129',
    assigned_at = now(),
    updated_at = now(),
    notes = 'Historical fixture backfill from Sheet DB row 151 (Zidane)'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND slot_number = 150
  AND sheet_row = 151;

-- 2. Ensure all member-assigned slots are marked OCCUPIED
UPDATE public.guild_roster_slots
SET slot_state = 'OCCUPIED'
WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'
  AND member_id IS NOT NULL;

-- 3. Replace assign_roster_slot_atomic with state-machine-aware implementation
CREATE OR REPLACE FUNCTION public.assign_roster_slot_atomic(
    p_guild_id UUID,
    p_member_id UUID,
    p_target_slot INTEGER DEFAULT NULL
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_slot_record RECORD;
    v_resolved_slot INTEGER;
BEGIN
    IF p_guild_id IS NULL OR p_member_id IS NULL THEN
        RETURN jsonb_build_object('success', false, 'error', 'guild_id and member_id are required.');
    END IF;

    -- Verify member is Active
    PERFORM 1 FROM public.members WHERE id = p_member_id AND guild_id = p_guild_id AND status = 'Active';
    IF NOT FOUND THEN
        RETURN jsonb_build_object('success', false, 'error', 'Member not found or not Active in specified guild.');
    END IF;

    -- Check if member already owns a slot
    SELECT slot_number, sheet_row, slot_state INTO v_slot_record
    FROM public.guild_roster_slots
    WHERE guild_id = p_guild_id AND member_id = p_member_id;

    IF FOUND THEN
        RETURN jsonb_build_object(
            'success', true,
            'slot_number', v_slot_record.slot_number,
            'sheet_row', v_slot_record.sheet_row,
            'slot_state', v_slot_record.slot_state,
            'already_assigned', true
        );
    END IF;

    PERFORM pg_advisory_xact_lock(hashtext('roster_slot_' || p_guild_id::text));

    IF p_target_slot IS NOT NULL THEN
        SELECT * INTO v_slot_record
        FROM public.guild_roster_slots
        WHERE guild_id = p_guild_id AND slot_number = p_target_slot
        FOR UPDATE;

        IF NOT FOUND THEN
            RETURN jsonb_build_object('success', false, 'code', 'SLOT_NOT_FOUND', 'error', format('Slot %s does not exist.', p_target_slot));
        END IF;

        IF v_slot_record.slot_state <> 'AVAILABLE' OR v_slot_record.member_id IS NOT NULL THEN
            RETURN jsonb_build_object(
                'success', false,
                'code', 'SLOT_NOT_AVAILABLE',
                'error', format('Slot %s cannot be assigned: Current state is %s.', p_target_slot, v_slot_record.slot_state)
            );
        END IF;

        v_resolved_slot := p_target_slot;
    ELSE
        -- Select first genuinely AVAILABLE slot (immune to NULL-notes logic)
        SELECT slot_number INTO v_resolved_slot
        FROM public.guild_roster_slots
        WHERE guild_id = p_guild_id 
          AND slot_state = 'AVAILABLE'
          AND member_id IS NULL
        ORDER BY slot_number ASC
        LIMIT 1
        FOR UPDATE;

        IF v_resolved_slot IS NULL THEN
            RETURN jsonb_build_object(
                'success', false,
                'code', 'NO_AVAILABLE_SLOTS',
                'error', 'No available roster slots. Contested and pending-archive slots are protected.'
            );
        END IF;
    END IF;

    -- Assign slot
    UPDATE public.guild_roster_slots
    SET member_id = p_member_id,
        slot_state = 'OCCUPIED',
        assigned_at = now(),
        updated_at = now(),
        notes = 'Assigned via assign_roster_slot_atomic'
    WHERE guild_id = p_guild_id AND slot_number = v_resolved_slot;

    RETURN jsonb_build_object(
        'success', true,
        'slot_number', v_resolved_slot,
        'sheet_row', v_resolved_slot + 1,
        'slot_state', 'OCCUPIED',
        'already_assigned', false
    );
END;
$$;

-- 4. Function to mark slot PENDING_ARCHIVE when a member departs/deactivates
CREATE OR REPLACE FUNCTION public.mark_slot_pending_archive_atomic(
    p_guild_id UUID,
    p_member_id UUID
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_slot_record RECORD;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('roster_slot_' || p_guild_id::text));

    SELECT * INTO v_slot_record
    FROM public.guild_roster_slots
    WHERE guild_id = p_guild_id AND member_id = p_member_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN jsonb_build_object('success', false, 'error', 'No slot assigned to member.');
    END IF;

    UPDATE public.guild_roster_slots
    SET slot_state = 'PENDING_ARCHIVE',
        updated_at = now(),
        notes = 'Member deactivated; awaiting physical Google Sheet archival'
    WHERE id = v_slot_record.id;

    RETURN jsonb_build_object(
        'success', true,
        'slot_number', v_slot_record.slot_number,
        'sheet_row', v_slot_record.sheet_row,
        'slot_state', 'PENDING_ARCHIVE'
    );
END;
$$;

-- 5. Function to transition slot PENDING_ARCHIVE -> AVAILABLE after Google Sheets clearing
CREATE OR REPLACE FUNCTION public.confirm_slot_archived_and_cleared_atomic(
    p_guild_id UUID,
    p_slot_number INTEGER,
    p_expected_member_id UUID DEFAULT NULL
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_slot_record RECORD;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('roster_slot_' || p_guild_id::text));

    SELECT * INTO v_slot_record
    FROM public.guild_roster_slots
    WHERE guild_id = p_guild_id AND slot_number = p_slot_number
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN jsonb_build_object('success', false, 'code', 'SLOT_NOT_FOUND', 'error', 'Slot not found.');
    END IF;

    -- Idempotent check: if already cleared and AVAILABLE, succeed gracefully
    IF v_slot_record.slot_state = 'AVAILABLE' AND v_slot_record.member_id IS NULL THEN
        RETURN jsonb_build_object(
            'success', true,
            'slot_number', p_slot_number,
            'sheet_row', v_slot_record.sheet_row,
            'slot_state', 'AVAILABLE',
            'already_cleared', true
        );
    END IF;

    IF v_slot_record.slot_state <> 'PENDING_ARCHIVE' THEN
        RETURN jsonb_build_object(
            'success', false, 
            'code', 'INVALID_STATE', 
            'error', format('Slot %s is in state %s, not PENDING_ARCHIVE.', p_slot_number, v_slot_record.slot_state)
        );
    END IF;

    IF p_expected_member_id IS NOT NULL AND v_slot_record.member_id IS DISTINCT FROM p_expected_member_id THEN
        RETURN jsonb_build_object(
            'success', false,
            'code', 'MEMBER_MISMATCH',
            'error', format('Slot %s expected member %s but found %s.', p_slot_number, p_expected_member_id, v_slot_record.member_id)
        );
    END IF;

    UPDATE public.guild_roster_slots
    SET member_id = NULL,
        slot_state = 'AVAILABLE',
        updated_at = now(),
        notes = 'Cleared and verified available for new recruit'
    WHERE guild_id = p_guild_id AND slot_number = p_slot_number;

    RETURN jsonb_build_object(
        'success', true,
        'slot_number', p_slot_number,
        'sheet_row', v_slot_record.sheet_row,
        'slot_state', 'AVAILABLE',
        'already_cleared', false
    );
END;
$$;

-- 6. Updated apply_guild_import_atomic to support two-stage handoff
CREATE OR REPLACE FUNCTION public.apply_guild_import_atomic(
  p_guild_id uuid,
  p_import_payload jsonb,
  p_actor_ign text DEFAULT 'GodAdmin',
  p_actor_role text DEFAULT 'godadmin',
  p_client_ip text DEFAULT NULL,
  p_user_agent text DEFAULT NULL
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_file_checksum text;
  v_filename text;
  v_active_count int;
  v_updated_count int := 0;
  v_new_count int := 0;
  v_inactive_count int := 0;
  v_row jsonb;
  v_member_id uuid;
  v_new_ign text;
  v_old_ign text;
  v_new_class text;
  v_gear_score numeric;
  v_title text;
  v_classification text;
  v_existing_prev_igns text[];
  v_prev_stats jsonb;
  v_merged_stats jsonb;
  v_assigned_slot int;
  v_pending_slot_member_ids uuid[] := ARRAY[]::uuid[];
  v_now timestamptz := now();
BEGIN
  IF p_guild_id IS NULL THEN
    RETURN jsonb_build_object('success', false, 'code', 'INVALID_GUILD', 'error', 'Guild ID is required.');
  END IF;

  PERFORM pg_advisory_xact_lock(hashtext('guild_import_' || p_guild_id::text));

  v_file_checksum := btrim(COALESCE(p_import_payload->>'file_checksum', ''));
  v_filename := btrim(COALESCE(p_import_payload->>'file_name', 'import.csv'));

  IF v_file_checksum = '' THEN
    RETURN jsonb_build_object('success', false, 'code', 'MISSING_CHECKSUM', 'error', 'Import payload is missing file checksum.');
  END IF;

  PERFORM 1 FROM public.audit_logs
  WHERE action = 'OFFICIAL_CSV_IMPORT'
    AND details->>'file_checksum' = v_file_checksum;

  IF FOUND THEN
    RETURN jsonb_build_object(
      'success', true,
      'already_imported', true,
      'code', 'ALREADY_IMPORTED',
      'message', format('File "%s" (SHA: %s) was already imported. Zero mutations applied.', v_filename, substring(v_file_checksum from 1 for 8))
    );
  END IF;

  IF COALESCE((p_import_payload->'summary'->>'unresolvedCount')::int, 0) > 0 THEN
    RETURN jsonb_build_object('success', false, 'code', 'UNRESOLVED_IDENTITIES', 'error', 'Cannot confirm import: All records must have an explicit verified outcome.');
  END IF;

  FOR v_row IN SELECT * FROM jsonb_array_elements(COALESCE(p_import_payload->'rows', '[]'::jsonb))
  LOOP
    v_classification := v_row->>'classification';

    -- A. Updated or Renamed Active Member
    IF v_classification = 'updated' AND v_row->>'memberId' IS NOT NULL THEN
      v_member_id := (v_row->>'memberId')::uuid;
      v_new_ign := btrim(COALESCE(v_row->>'player', ''));
      v_new_class := btrim(COALESCE(v_row->>'normalizedClass', ''));
      v_gear_score := COALESCE((v_row->>'gearScore')::numeric, 0);
      v_title := btrim(COALESCE(v_row->>'title', ''));

      SELECT previous_igns, ign INTO v_existing_prev_igns, v_old_ign
      FROM public.members
      WHERE id = v_member_id AND guild_id = p_guild_id
      FOR UPDATE;

      IF FOUND THEN
        v_existing_prev_igns := COALESCE(v_existing_prev_igns, ARRAY[]::text[]);
        IF v_old_ign <> v_new_ign AND NOT (v_old_ign = ANY(v_existing_prev_igns)) THEN
          v_existing_prev_igns := array_append(v_existing_prev_igns, v_old_ign);
        END IF;

        UPDATE public.members
        SET ign = v_new_ign,
            main_class = v_new_class,
            previous_igns = v_existing_prev_igns,
            updated_at = v_now
        WHERE id = v_member_id;

        SELECT stats INTO v_prev_stats
        FROM public.member_stats
        WHERE member_id = v_member_id
          AND (source IS NULL OR source != 'member_proof')
        ORDER BY captured_at DESC
        LIMIT 1;

        v_prev_stats := COALESCE(v_prev_stats, '{}'::jsonb);
        v_merged_stats := v_prev_stats || jsonb_build_object(
          'gearRating', v_gear_score,
          'title', COALESCE(NULLIF(v_title, ''), v_prev_stats->>'title', '')
        );

        INSERT INTO public.member_stats (member_id, stats, source, captured_at)
        VALUES (v_member_id, v_merged_stats, 'official_csv_import', v_now);

        v_updated_count := v_updated_count + 1;
      END IF;

    -- B. Confirmed New Member
    ELSIF v_classification = 'new' THEN
      v_new_ign := btrim(COALESCE(v_row->>'player', ''));
      v_new_class := btrim(COALESCE(v_row->>'normalizedClass', ''));
      v_gear_score := COALESCE((v_row->>'gearScore')::numeric, 0);
      v_title := btrim(COALESCE(v_row->>'title', ''));
      v_member_id := gen_random_uuid();

      INSERT INTO public.members (
        id, guild_id, ign, main_class, role, rank, status, main_team_assignment, previous_igns, created_at, updated_at
      ) VALUES (
        v_member_id, p_guild_id, v_new_ign, v_new_class, 'DPS', 'Member', 'Active', 'Bench', ARRAY[]::text[], v_now, v_now
      );

      INSERT INTO public.member_stats (member_id, stats, source, captured_at)
      VALUES (v_member_id, jsonb_build_object('gearRating', v_gear_score, 'title', v_title), 'official_csv_import', v_now);

      v_new_count := v_new_count + 1;

      -- Check if an uncontested AVAILABLE slot exists:
      SELECT slot_number INTO v_assigned_slot
      FROM public.guild_roster_slots
      WHERE guild_id = p_guild_id AND slot_state = 'AVAILABLE' AND member_id IS NULL
      ORDER BY slot_number ASC
      LIMIT 1
      FOR UPDATE;

      IF v_assigned_slot IS NOT NULL THEN
        UPDATE public.guild_roster_slots
        SET member_id = v_member_id,
            slot_state = 'OCCUPIED',
            assigned_at = v_now,
            updated_at = v_now,
            notes = 'Assigned via official import'
        WHERE guild_id = p_guild_id AND slot_number = v_assigned_slot;
      ELSE
        -- Queued for two-stage reconciliation assignment
        v_pending_slot_member_ids := array_append(v_pending_slot_member_ids, v_member_id);
      END IF;

    -- C. Confirmed Proposed Inactive Member
    ELSIF v_classification = 'missing' AND v_row->>'memberId' IS NOT NULL THEN
      v_member_id := (v_row->>'memberId')::uuid;
      UPDATE public.members
      SET status = 'Inactive',
          updated_at = v_now
      WHERE id = v_member_id AND guild_id = p_guild_id;

      -- Transition slot to PENDING_ARCHIVE
      UPDATE public.guild_roster_slots
      SET slot_state = 'PENDING_ARCHIVE',
          updated_at = v_now,
          notes = 'Member deactivated via official import; awaiting physical Sheet archival'
      WHERE guild_id = p_guild_id AND member_id = v_member_id;

      v_inactive_count := v_inactive_count + 1;
    END IF;
  END LOOP;

  -- 6. Enforce 150-Active Capacity Ceiling
  SELECT count(*) INTO v_active_count
  FROM public.members
  WHERE guild_id = p_guild_id AND status = 'Active';

  IF v_active_count > 150 THEN
    RAISE EXCEPTION 'Active guild membership (%) exceeds the maximum capacity of 150 members.', v_active_count;
  END IF;

  -- 7. Insert Persistent Outbox Audit Log
  INSERT INTO public.audit_logs (
    guild_id, category, action, entity_type, actor_ign, actor_role, target_name, client_ip, user_agent, details, created_at
  ) VALUES (
    p_guild_id,
    'GUILD_IMPORT',
    'OFFICIAL_CSV_IMPORT',
    'guild',
    COALESCE(p_actor_ign, 'GodAdmin'),
    COALESCE(p_actor_role, 'godadmin'),
    v_filename,
    p_client_ip,
    p_user_agent,
    p_import_payload || jsonb_build_object(
      'sync_status', 'pending',
      'final_active_count', v_active_count,
      'updated_count', v_updated_count,
      'new_count', v_new_count,
      'inactive_count', v_inactive_count,
      'pending_slot_member_ids', to_jsonb(v_pending_slot_member_ids),
      'applied_at', v_now
    ),
    v_now
  );

  RETURN jsonb_build_object(
    'success', true,
    'final_active_count', v_active_count,
    'updated_count', v_updated_count,
    'new_count', v_new_count,
    'inactive_count', v_inactive_count,
    'pending_slot_count', COALESCE(array_length(v_pending_slot_member_ids, 1), 0),
    'pending_slot_member_ids', to_jsonb(v_pending_slot_member_ids),
    'file_name', v_filename,
    'checksum', v_file_checksum
  );
END;
$$;

REVOKE ALL ON FUNCTION public.apply_guild_import_atomic(uuid, jsonb, text, text, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.apply_guild_import_atomic(uuid, jsonb, text, text, text, text) TO service_role;

REVOKE ALL ON FUNCTION public.assign_roster_slot_atomic(uuid, uuid, integer) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.assign_roster_slot_atomic(uuid, uuid, integer) TO service_role;

REVOKE ALL ON FUNCTION public.mark_slot_pending_archive_atomic(uuid, uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.mark_slot_pending_archive_atomic(uuid, uuid) TO service_role;

REVOKE ALL ON FUNCTION public.confirm_slot_archived_and_cleared_atomic(uuid, integer, uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.confirm_slot_archived_and_cleared_atomic(uuid, integer, uuid) TO service_role;

-- 6b. Cross-Process Worker Lease Coordination (Self-Expiring & Leak-Proof)
CREATE TABLE IF NOT EXISTS public.guild_worker_leases (
    guild_id UUID NOT NULL,
    lease_name TEXT NOT NULL,
    locked_by TEXT NOT NULL,
    locked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (guild_id, lease_name)
);

CREATE OR REPLACE FUNCTION public.acquire_worker_lease_atomic(
    p_guild_id UUID,
    p_lease_name TEXT,
    p_worker_id TEXT,
    p_duration_seconds INT DEFAULT 60
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_acquired BOOLEAN := false;
BEGIN
    INSERT INTO public.guild_worker_leases (guild_id, lease_name, locked_by, locked_at, expires_at)
    VALUES (p_guild_id, p_lease_name, p_worker_id, now(), now() + (p_duration_seconds || ' seconds')::interval)
    ON CONFLICT (guild_id, lease_name) DO UPDATE
    SET locked_by = p_worker_id,
        locked_at = now(),
        expires_at = now() + (p_duration_seconds || ' seconds')::interval
    WHERE public.guild_worker_leases.expires_at < now()
       OR public.guild_worker_leases.locked_by = p_worker_id;

    IF FOUND THEN
        v_acquired := true;
    END IF;

    RETURN v_acquired;
END;
$$;

CREATE OR REPLACE FUNCTION public.release_worker_lease_atomic(
    p_guild_id UUID,
    p_lease_name TEXT,
    p_worker_id TEXT
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
    DELETE FROM public.guild_worker_leases
    WHERE guild_id = p_guild_id
      AND lease_name = p_lease_name
      AND locked_by = p_worker_id;

    RETURN FOUND;
END;
$$;

REVOKE ALL ON FUNCTION public.acquire_worker_lease_atomic(UUID, TEXT, TEXT, INT) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.acquire_worker_lease_atomic(UUID, TEXT, TEXT, INT) TO service_role;

REVOKE ALL ON FUNCTION public.release_worker_lease_atomic(UUID, TEXT, TEXT) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.release_worker_lease_atomic(UUID, TEXT, TEXT) TO service_role;

-- 7. Verification assertions
DO $$
DECLARE
    v_assigned_count INT;
    v_occupied_count INT;
    v_contested_count INT;
    v_spade_slot RECORD;
BEGIN
    SELECT count(*) INTO v_assigned_count
    FROM public.guild_roster_slots
    WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0' AND member_id IS NOT NULL;

    SELECT count(*) INTO v_occupied_count
    FROM public.guild_roster_slots
    WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0' AND slot_state = 'OCCUPIED';

    SELECT count(*) INTO v_contested_count
    FROM public.guild_roster_slots
    WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0' AND slot_state = 'CONTESTED';

    SELECT slot_number, sheet_row, member_id, slot_state INTO v_spade_slot
    FROM public.guild_roster_slots
    WHERE guild_id = '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0' AND slot_number = 78;

    IF v_assigned_count <> 149 THEN
        RAISE EXCEPTION 'Backfill validation failed: Expected 149 assigned members, got %', v_assigned_count;
    END IF;

    IF v_occupied_count <> 149 THEN
        RAISE EXCEPTION 'Backfill validation failed: Expected 149 OCCUPIED slots, got %', v_occupied_count;
    END IF;

    IF v_contested_count <> 1 THEN
        RAISE EXCEPTION 'Backfill validation failed: Expected 1 CONTESTED slot (Spade row 79), got %', v_contested_count;
    END IF;

    IF v_spade_slot.member_id IS NOT NULL OR v_spade_slot.slot_state <> 'CONTESTED' THEN
        RAISE EXCEPTION 'Backfill validation failed: Slot 78 (Spade) must have member_id = NULL and slot_state = CONTESTED, found member_id % state %', v_spade_slot.member_id, v_spade_slot.slot_state;
    END IF;

    RAISE NOTICE 'Migration 19 backfill successfully validated: 149 OCCUPIED slots, 1 CONTESTED slot (Slot 78 / Row 79, Spade).';
END;
$$;

-- IMPORTANT: This migration is a PROPOSAL. It has NOT been executed.
COMMIT;
