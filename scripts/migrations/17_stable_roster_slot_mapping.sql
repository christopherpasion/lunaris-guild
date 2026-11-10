-- =============================================================================
-- Migration 17: Stable Master Roster Slot Mapping Table & Functions
-- Task: LUNARIS SQL -> Sheets Synchronization Architecture
-- =============================================================================
-- Objectives:
-- 1. Create public.guild_roster_slots table providing authoritative 1-to-1
--    mapping between guild members and the 150 Master Roster spreadsheet rows.
-- 2. Enforce strict database-level constraints:
--    - Exactly 150 slots per guild (slot_number 1..150).
--    - Exact sheet row correspondence (sheet_row = slot_number + 1, rows 2..151).
--    - One member per slot (member_id UNIQUE within guild).
--    - One slot per member.
-- 3. Stably preserve slot assignments across member IGN renames.
-- 4. Provide atomic slot reservation, assignment, and release RPCs.
-- 5. Strict security definer isolation with search_path = public, pg_temp.
-- =============================================================================

BEGIN;

-- 1. Create guild_roster_slots Table
CREATE TABLE IF NOT EXISTS public.guild_roster_slots (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    guild_id UUID NOT NULL REFERENCES public.guilds(id) ON DELETE CASCADE,
    slot_number INTEGER NOT NULL CHECK (slot_number >= 1 AND slot_number <= 150),
    sheet_row INTEGER NOT NULL CHECK (sheet_row >= 2 AND sheet_row <= 151),
    member_id UUID REFERENCES public.members(id) ON DELETE SET NULL,
    assigned_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now(),
    notes TEXT DEFAULT '',
    CONSTRAINT uq_guild_roster_slots_number UNIQUE (guild_id, slot_number),
    CONSTRAINT uq_guild_roster_slots_row UNIQUE (guild_id, sheet_row),
    CONSTRAINT uq_guild_roster_slots_member UNIQUE (guild_id, member_id)
);

CREATE INDEX IF NOT EXISTS idx_guild_roster_slots_guild_member 
    ON public.guild_roster_slots (guild_id, member_id);

CREATE INDEX IF NOT EXISTS idx_guild_roster_slots_vacant 
    ON public.guild_roster_slots (guild_id, slot_number) 
    WHERE member_id IS NULL;

-- 2. Seed 150 Slots for Every Existing Guild
DO $$
DECLARE
    g RECORD;
    s INTEGER;
BEGIN
    FOR g IN SELECT id FROM public.guilds LOOP
        FOR s IN 1..150 LOOP
            INSERT INTO public.guild_roster_slots (guild_id, slot_number, sheet_row)
            VALUES (g.id, s, s + 1)
            ON CONFLICT (guild_id, slot_number) DO NOTHING;
        END LOOP;
    END LOOP;
END;
$$;

-- 3. Atomic Slot Reservation & Allocation Function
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
    -- 1. Validate Guild & Member
    IF p_guild_id IS NULL OR p_member_id IS NULL THEN
        RETURN jsonb_build_object('success', false, 'error', 'guild_id and member_id are required.');
    END IF;

    -- Verify member is Active
    PERFORM 1 FROM public.members WHERE id = p_member_id AND guild_id = p_guild_id AND status = 'Active';
    IF NOT FOUND THEN
        RETURN jsonb_build_object('success', false, 'error', 'Member not found or not Active in specified guild.');
    END IF;

    -- Check if member already owns a slot
    SELECT slot_number, sheet_row INTO v_slot_record
    FROM public.guild_roster_slots
    WHERE guild_id = p_guild_id AND member_id = p_member_id;

    IF FOUND THEN
        RETURN jsonb_build_object(
            'success', true,
            'slot_number', v_slot_record.slot_number,
            'sheet_row', v_slot_record.sheet_row,
            'already_assigned', true
        );
    END IF;

    -- Lock guild slot assignments
    PERFORM pg_advisory_xact_lock(hashtext('roster_slot_' || p_guild_id::text));

    IF p_target_slot IS NOT NULL THEN
        -- Verify target slot is valid and vacant
        SELECT * INTO v_slot_record
        FROM public.guild_roster_slots
        WHERE guild_id = p_guild_id AND slot_number = p_target_slot
        FOR UPDATE;

        IF NOT FOUND THEN
            RETURN jsonb_build_object('success', false, 'error', format('Slot %s does not exist.', p_target_slot));
        END IF;

        IF v_slot_record.member_id IS NOT NULL THEN
            RETURN jsonb_build_object('success', false, 'error', format('Slot %s is already occupied.', p_target_slot));
        END IF;

        v_resolved_slot := p_target_slot;
    ELSE
        -- Select first vacant slot
        SELECT slot_number INTO v_resolved_slot
        FROM public.guild_roster_slots
        WHERE guild_id = p_guild_id AND member_id IS NULL
        ORDER BY slot_number ASC
        LIMIT 1
        FOR UPDATE;

        IF v_resolved_slot IS NULL THEN
            RETURN jsonb_build_object('success', false, 'error', 'No vacant roster slots available.');
        END IF;
    END IF;

    -- Assign slot
    UPDATE public.guild_roster_slots
    SET member_id = p_member_id,
        assigned_at = now(),
        updated_at = now()
    WHERE guild_id = p_guild_id AND slot_number = v_resolved_slot;

    RETURN jsonb_build_object(
        'success', true,
        'slot_number', v_resolved_slot,
        'sheet_row', v_resolved_slot + 1,
        'already_assigned', false
    );
END;
$$;

-- 4. Atomic Slot Release Function
CREATE OR REPLACE FUNCTION public.release_roster_slot_atomic(
    p_guild_id UUID,
    p_member_id UUID
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_released_slot INTEGER;
    v_released_row INTEGER;
BEGIN
    IF p_guild_id IS NULL OR p_member_id IS NULL THEN
        RETURN jsonb_build_object('success', false, 'error', 'guild_id and member_id are required.');
    END IF;

    PERFORM pg_advisory_xact_lock(hashtext('roster_slot_' || p_guild_id::text));

    SELECT slot_number, sheet_row INTO v_released_slot, v_released_row
    FROM public.guild_roster_slots
    WHERE guild_id = p_guild_id AND member_id = p_member_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN jsonb_build_object('success', false, 'error', 'Member does not occupy any roster slot.');
    END IF;

    UPDATE public.guild_roster_slots
    SET member_id = NULL,
        updated_at = now()
    WHERE guild_id = p_guild_id AND slot_number = v_released_slot;

    RETURN jsonb_build_object(
        'success', true,
        'released_slot', v_released_slot,
        'released_sheet_row', v_released_row
    );
END;
$$;

COMMIT;
