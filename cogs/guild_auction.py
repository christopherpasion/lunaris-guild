import logging
import asyncio
import hashlib
import time
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, Any, Tuple

import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
import database
from services.auction_parser import parse_auction_post, sanitize_item_name, canonicalize_item_name
import services.sheets as ss
from services.sheets_queue import pace_sheets_api_call, classify_sheets_exception
from services.discord_utils import UserEphemeralManager, is_officer, COMMANDER_ROLE_ID, ResilientView, resolve_interaction_ign
from services.supabase_service import (
    sync_auction_requests_to_supabase,
    update_auction_request_status_in_supabase,
    cancel_auction_requests_in_supabase,
    cancel_single_auction_item_in_supabase,
    fetch_pending_web_auction_requests,
    get_active_member_by_discord_id,
)

logger = logging.getLogger("GuildAuction")


def _safe_supabase_auction_action(action_type: str, *args, **kwargs) -> None:
    """Executes a Supabase auction operation, cleanly falling back to SQLite Outbox on error."""
    try:
        merged_kwargs = dict(kwargs)
        merged_kwargs.setdefault("raise_on_error", True)
        if action_type == "sync_requests":
            sync_auction_requests_to_supabase(*args, **merged_kwargs)
        elif action_type == "update_status":
            update_auction_request_status_in_supabase(*args, **merged_kwargs)
        elif action_type == "cancel_single":
            cancel_single_auction_item_in_supabase(*args, **merged_kwargs)
        elif action_type == "cancel_all":
            cancel_auction_requests_in_supabase(*args, **merged_kwargs)
    except Exception as exc:
        logger.warning(f"Direct Supabase auction {action_type} failed ({exc}); enqueuing to outbox.")
        try:
            from db.outbox import enqueue_outbox_event
            if action_type == "sync_requests":
                units = args[0] if args else kwargs.get("units", [])
                serializable = []
                for u in units:
                    if hasattr(u, "to_dict"):
                        serializable.append(u.to_dict())
                    elif hasattr(u, "__dict__"):
                        serializable.append(dict(u.__dict__))
                    elif isinstance(u, dict):
                        serializable.append(u)
                    else:
                        serializable.append(str(u))
                enqueue_outbox_event("AUCTION_REQUEST_SYNC", {"units": serializable})
            elif action_type == "update_status":
                req_id = args[0] if len(args) > 0 else kwargs.get("req_id")
                status = args[1] if len(args) > 1 else kwargs.get("status")
                enqueue_outbox_event("AUCTION_STATUS_SYNC", {"request_id": req_id, "status": status})
            elif action_type == "cancel_single":
                msg_id = args[0] if len(args) > 0 else kwargs.get("msg_id")
                item = args[1] if len(args) > 1 else kwargs.get("item_name")
                enqueue_outbox_event("AUCTION_CANCEL_ITEM", {"message_id": msg_id, "item_name": item})
            elif action_type == "cancel_all":
                msg_id = args[0] if args else kwargs.get("msg_id")
                enqueue_outbox_event("AUCTION_CANCEL_ALL", {"message_id": msg_id})
        except Exception as oerr:
            logger.error(f"Failed to enqueue auction outbox event ({action_type}): {oerr}")


def is_auction_manager(target: Any) -> bool:
    """Returns True if the target user/interaction is an Officer, Warden, Admin, or Commander."""
    if is_officer(target):
        return True
    user = target.user if isinstance(target, discord.Interaction) else target
    user_roles = getattr(user, "roles", [])
    user_role_ids = {r.id for r in user_roles}
    return COMMANDER_ROLE_ID in user_role_ids


def build_category_embed(category: str, icon: str, color: int) -> discord.Embed:
    queue = database.get_pending_bidding_queue(category)
    if not queue:
        embed = discord.Embed(
            title=f"{icon} {category} Bidding Queue",
            description=f"There are currently no active pending requests for **{category}**.",
            color=color
        )
        embed.set_footer(text="LUNARIS Guild Auction • Live Ledger")
        return embed

    total_items = len(queue)
    total_units_category = sum(sum(b["qty"] for b in bidders) for bidders in queue.values())

    lines = []
    for item_name, bidders in queue.items():
        total_item_units = sum(b["qty"] for b in bidders)
        unit_suffix = "unit" if total_item_units == 1 else "units"
        lines.append(f"### {item_name} ({total_item_units} {unit_suffix} requested)")
        for idx, b in enumerate(bidders, start=1):
            qty_str = f" (x{b['qty']})" if b["qty"] > 1 else ""
            lines.append(f"{idx}. **{b['ign']}**{qty_str}")
        lines.append("")

    full_text = "\n".join(lines)
    if len(full_text) > 4000:
        full_text = full_text[:3950] + "\n*...queue truncated for display limit*"

    embed = discord.Embed(
        title=f"{icon} {category} Bidding Queue ({total_items} items, {total_units_category} total units)",
        description=full_text,
        color=color
    )
    embed.set_footer(text="Queue follows member priority ranking, then request time • Officers award loot")
    return embed


def build_my_bids_embed(
    user_id: int,
    user_display_name: str,
    ign: Optional[str] = None,
) -> Tuple[discord.Embed, List[Dict[str, Any]]]:
    resolved_ign = (ign or "").strip()
    if not resolved_ign and int(user_id or 0) > 0:
        try:
            m_data = database.get_member_by_user_id(user_id)
            if isinstance(m_data, dict):
                resolved_ign = (m_data.get("ign") or "").strip()
        except Exception:
            resolved_ign = ""

    try:
        bids = database.get_user_active_bids(user_id, ign=resolved_ign or None)
    except TypeError:
        bids = database.get_user_active_bids(user_id)

    if not bids:
        display_label = resolved_ign or user_display_name
        embed = discord.Embed(
            title="📋 My Guild Auction Bids",
            description=(
                f"👤 **Member**: `{display_label}`\n"
                f"📦 **Active Bids**: `0 / 20 pending items`\n\n"
                f"You currently have no active bids in Guild Auction.\n\n"
                f"**How to place a bid:**\n"
                f"Post in this channel using this format:\n"
                f"```yaml\n"
                f"Category: Gear\n"
                f"Item: Lvl 90 Royal Bow\n"
                f"Qty: 1\n"
                f"```"
            ),
            color=discord.Color.blue()
        )
        embed.set_footer(text="LUNARIS Guild Auction • Personal Ledger")
        return embed, []

    total_units = sum(b.get("qty", 1) for b in bids)
    ign = bids[0].get("ign") or user_display_name
    lines = [
        f"👤 **Member**: `{ign}`\n"
        f"📦 **Active Bids**: `{len(bids)} item(s) ({total_units} total units)`\n"
    ]

    cat_icons = {"Card": "🎴", "Gear": "⚔️", "Relic": "🏺", "Chest": "📦", "Material": "💎"}

    for idx, b in enumerate(bids, start=1):
        item_name = b["display_item"]
        cat = b.get("category", "Item")
        c_icon = cat_icons.get(cat, "🏷️")
        qty = b.get("qty", 1)
        created_at = b.get("created_at", "")
        msg_link = b.get("message_link", "")

        pos, total = database.get_member_queue_position(item_name, created_at, ign=b.get("ign"))
        b["_queue_pos"] = pos
        b["_queue_total"] = total
        pos_str = f"**#{pos} of {total}**" if total > 1 else "**#1 (Next in line!)**"
        link_str = f" • [🔗 Jump to Post]({msg_link})" if msg_link else ""

        qty_str = f"x{qty}" if qty > 1 else "1 unit"
        lines.append(
            f"**{idx}. {c_icon} {item_name}** ({qty_str})\n"
            f"   └ Queue: {pos_str}{link_str}"
        )

    lines.append("\n💡 *To change quantity, cancel the old request and post a new one. Use the dropdown to cancel one item, or delete the post to cancel its pending items.*")

    full_desc = "\n".join(lines)
    if len(full_desc) > 4000:
        full_desc = full_desc[:3940] + "\n*...bids list truncated for display limit*"

    embed = discord.Embed(
        title="📋 My Guild Auction Bids",
        description=full_desc,
        color=discord.Color.green()
    )
    embed.set_footer(text="LUNARIS Guild Auction • Personal Ledger")
    return embed, bids


def _prepare_panel_tab_data(
    tab: str,
    interaction: discord.Interaction,
    cancel_notice: Optional[str] = None,
) -> Tuple[discord.Embed, List[Dict[str, Any]]]:
    """Builds ephemeral auction panel embed and bid list synchronously inside a worker thread."""
    if tab == "Card":
        return build_category_embed("Card", "🎴", 0x9B59B6), []
    if tab == "Gear":
        return build_category_embed("Gear", "⚔️", 0xE67E22), []
    if tab == "Relic":
        return build_category_embed("Relic", "🏺", 0x1ABC9C), []
    if tab == "Chest":
        return build_category_embed("Chest", "📦", 0xE91E63), []
    if tab == "Material":
        return build_category_embed("Material", "💎", 0x38BDF8), []
    if tab == "My Bids":
        resolved_ign = resolve_interaction_ign(interaction)
        embed, bids = build_my_bids_embed(interaction.user.id, interaction.user.display_name, ign=resolved_ign)
        if cancel_notice:
            combined = f"{cancel_notice}\n\n" + (embed.description or "")
            if len(combined) > 4000:
                combined = combined[:3940] + "\n*...bids list truncated for display limit*"
            embed.description = combined
        return embed, bids
    return build_category_embed("Card", "🎴", 0x9B59B6), []


class AuctionCancelSelect(discord.ui.Select):
    def __init__(self, panel_view: "AuctionEphemeralPanelView", bids: List[Dict[str, Any]], page: int = 0):
        page_size = 25
        total_pages = max(1, (len(bids) + page_size - 1) // page_size)
        safe_page = max(0, min(int(page or 0), total_pages - 1))
        page_bids = bids[safe_page * page_size : (safe_page + 1) * page_size]

        self._cancel_option_map: Dict[str, Tuple[int, str]] = {}
        options = []
        for idx, b in enumerate(page_bids):
            item_name = b["display_item"]
            qty = b.get("qty", 1)
            msg_id = int(b["message_id"])
            created_at = b.get("created_at", "")
            pos = b.get("_queue_pos")
            total = b.get("_queue_total")
            if pos is None or total is None:
                pos, total = database.get_member_queue_position(item_name, created_at, ign=b.get("ign"))

            label = f"{item_name[:50]} (x{qty})"
            desc = f"Queue #{pos} of {total}"[:100]
            raw_val = f"{msg_id}::{item_name}"
            if len(raw_val) <= 100 and not raw_val.startswith("cancel::") and raw_val not in self._cancel_option_map:
                val = raw_val
            else:
                digest = hashlib.sha1(f"{msg_id}:{item_name}:{idx}".encode("utf-8")).hexdigest()[:16]
                val = f"cancel::{msg_id}::{digest}"
            self._cancel_option_map[val] = (msg_id, item_name)
            options.append(discord.SelectOption(label=label, description=desc, value=val, emoji="🗑️"))

        placeholder = (
            f"🗑️ Select an item to cancel (Page {safe_page + 1}/{total_pages})..."
            if total_pages > 1
            else "🗑️ Select an item to cancel your bid..."
        )
        super().__init__(
            placeholder=placeholder,
            min_values=1,
            max_values=1,
            options=options,
            row=2
        )
        self.panel_view = panel_view

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.panel_view.user_id:
            await interaction.response.send_message("❌ This panel belongs to another member.", ephemeral=True)
            return

        selected = self.values[0] if self.values else ""
        resolved = self._cancel_option_map.get(selected)
        if resolved is not None:
            msg_id, item_name = resolved
        else:
            try:
                if selected.startswith("cancel::"):
                    raise ValueError("Unmapped hashed cancel key")
                msg_id_str, item_name = selected.split("::", 1)
                msg_id = int(msg_id_str)
                if not item_name:
                    raise ValueError("Empty item name")
            except Exception:
                await interaction.response.send_message("❌ Invalid or expired selection.", ephemeral=True)
                return

        # Cancel in SQLite off the asyncio event loop
        def _cancel_and_check_pending() -> Tuple[int, bool]:
            resolved_ign = (resolve_interaction_ign(interaction) or "").strip() or None
            try:
                cnt = database.cancel_single_auction_item(msg_id, item_name, interaction.user.id, ign=resolved_ign)
            except TypeError:
                cnt = database.cancel_single_auction_item(msg_id, item_name, interaction.user.id)
            if cnt == 0:
                return 0, False
            remaining_units = database.get_auction_requests_by_message_id(msg_id)
            return cnt, any(r.get("status") == "Pending" for r in remaining_units)

        cancelled_count, has_pending = await asyncio.to_thread(_cancel_and_check_pending)
        if cancelled_count == 0:
            await self.panel_view.switch_tab(
                interaction,
                "My Bids",
                cancel_notice=f"⚠️ Bid for **`{item_name[:80]}`** was already cancelled or awarded.",
                bid_page=getattr(self.panel_view, "bid_page", 0),
            )
            return

        # Dual-write cancellation to Supabase with outbox fallback
        asyncio.get_running_loop().run_in_executor(None, _safe_supabase_auction_action, "cancel_single", msg_id, item_name)

        # Trigger background sync to Google Sheets
        if self.panel_view.cog:
            self.panel_view.cog.bot.loop.create_task(self.panel_view.cog.sync_to_sheets())

        # Update message reaction if no pending units remain for this message
        if not has_pending and self.panel_view.cog:
            try:
                ch_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
                ch = self.panel_view.cog.bot.get_channel(ch_id)
                if ch:
                    target_msg = await ch.fetch_message(msg_id)
                    await target_msg.remove_reaction("✅", self.panel_view.cog.bot.user)
                    await target_msg.add_reaction("🚫")
            except Exception:
                pass

        # Refresh My Bids view in-place
        await self.panel_view.switch_tab(
            interaction,
            "My Bids",
            cancel_notice=f"🗑️ Successfully cancelled bid for **`{item_name[:80]}`**.",
            bid_page=getattr(self.panel_view, "bid_page", 0),
        )


class AuctionEphemeralPanelView(ResilientView):
    def __init__(self, user_id: int, cog: Optional["GuildAuction"] = None, active_tab: str = "Card", bid_page: int = 0):
        super().__init__(timeout=180)
        self.user_id = user_id
        self.cog = cog
        self.active_tab = active_tab
        self.bid_page = max(0, int(bid_page or 0))

        s_card = discord.ButtonStyle.primary if active_tab == "Card" else discord.ButtonStyle.secondary
        s_gear = discord.ButtonStyle.primary if active_tab == "Gear" else discord.ButtonStyle.secondary
        s_relic = discord.ButtonStyle.primary if active_tab == "Relic" else discord.ButtonStyle.secondary
        s_chest = discord.ButtonStyle.primary if active_tab == "Chest" else discord.ButtonStyle.secondary
        s_material = discord.ButtonStyle.primary if active_tab == "Material" else discord.ButtonStyle.secondary
        s_my = discord.ButtonStyle.success if active_tab == "My Bids" else discord.ButtonStyle.secondary

        btn_card = discord.ui.Button(label="Cards Queue", emoji="🎴", style=s_card, row=0, custom_id="panel_tab_card")
        async def card_cb(i: discord.Interaction):
            await self.switch_tab(i, "Card")
        btn_card.callback = card_cb
        self.add_item(btn_card)

        btn_gear = discord.ui.Button(label="Gear Queue", emoji="⚔️", style=s_gear, row=0, custom_id="panel_tab_gear")
        async def gear_cb(i: discord.Interaction):
            await self.switch_tab(i, "Gear")
        btn_gear.callback = gear_cb
        self.add_item(btn_gear)

        btn_relic = discord.ui.Button(label="Relics Queue", emoji="🏺", style=s_relic, row=0, custom_id="panel_tab_relic")
        async def relic_cb(i: discord.Interaction):
            await self.switch_tab(i, "Relic")
        btn_relic.callback = relic_cb
        self.add_item(btn_relic)

        btn_chest = discord.ui.Button(label="Chests Queue", emoji="📦", style=s_chest, row=0, custom_id="panel_tab_chest")
        async def chest_cb(i: discord.Interaction):
            await self.switch_tab(i, "Chest")
        btn_chest.callback = chest_cb
        self.add_item(btn_chest)

        btn_material = discord.ui.Button(label="Materials Queue", emoji="💎", style=s_material, row=0, custom_id="panel_tab_material")
        async def material_cb(i: discord.Interaction):
            await self.switch_tab(i, "Material")
        btn_material.callback = material_cb
        self.add_item(btn_material)

        btn_my = discord.ui.Button(label="My Bids", emoji="📋", style=s_my, row=1, custom_id="panel_tab_my_bids")
        async def my_cb(i: discord.Interaction):
            await self.switch_tab(i, "My Bids")
        btn_my.callback = my_cb
        self.add_item(btn_my)

    def attach_my_bids_controls(self, bids: List[Dict[str, Any]]):
        if not bids:
            return
        total_pages = max(1, (len(bids) + 24) // 25)
        self.bid_page = max(0, min(self.bid_page, total_pages - 1))
        self.add_item(AuctionCancelSelect(self, bids, page=self.bid_page))
        if total_pages > 1:
            btn_prev = discord.ui.Button(
                label="◀ Prev Bids",
                style=discord.ButtonStyle.secondary,
                disabled=(self.bid_page <= 0),
                row=3,
                custom_id="panel_my_bids_prev",
            )
            async def _prev_cb(i: discord.Interaction):
                await self.switch_tab(i, "My Bids", bid_page=max(0, self.bid_page - 1))
            btn_prev.callback = _prev_cb
            self.add_item(btn_prev)

            btn_next = discord.ui.Button(
                label="Next Bids ▶",
                style=discord.ButtonStyle.secondary,
                disabled=(self.bid_page >= total_pages - 1),
                row=3,
                custom_id="panel_my_bids_next",
            )
            async def _next_cb(i: discord.Interaction):
                await self.switch_tab(i, "My Bids", bid_page=min(total_pages - 1, self.bid_page + 1))
            btn_next.callback = _next_cb
            self.add_item(btn_next)

    async def switch_tab(self, interaction: discord.Interaction, tab: str, cancel_notice: Optional[str] = None, bid_page: int = 0):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ This panel belongs to another member.", ephemeral=True)
            return

        embed, bids = await asyncio.to_thread(_prepare_panel_tab_data, tab, interaction, cancel_notice)
        new_view = AuctionEphemeralPanelView(user_id=self.user_id, cog=self.cog, active_tab=tab, bid_page=bid_page)
        if tab == "My Bids" and bids:
            new_view.attach_my_bids_controls(bids)

        await interaction.response.edit_message(embed=embed, view=new_view)


class AuctionQueueView(ResilientView):
    def __init__(self, cog: Optional["GuildAuction"] = None):
        super().__init__(timeout=None)
        self.cog = cog
        web_url = getattr(config, "WEB_URL", "https://www.lunaris-guild.online").rstrip("/")
        self.add_item(
            discord.ui.Button(
                label="Open Guild Auction Website",
                style=discord.ButtonStyle.link,
                url=f"{web_url}/auction",
                row=0,
            )
        )

    async def _launch_ephemeral_panel(self, interaction: discord.Interaction, tab: str):
        cog = self.cog or interaction.client.get_cog("GuildAuction")
        embed, bids = await asyncio.to_thread(_prepare_panel_tab_data, tab, interaction)
        panel_view = AuctionEphemeralPanelView(user_id=interaction.user.id, cog=cog, active_tab=tab)
        if tab == "My Bids" and bids:
            panel_view.attach_my_bids_controls(bids)

        await interaction.response.send_message(embed=embed, view=panel_view, ephemeral=True)
        await UserEphemeralManager.register(
            interaction.user.id,
            interaction.channel_id,
            interaction,
            panel_view
        )


class LiveAuctionControlView(ResilientView):
    def __init__(
        self,
        event_name: str,
        cog: Optional["GuildAuction"] = None,
        selected_category: str = "All",
        selected_item: Optional[str] = None,
        session_awarded_history: Optional[List[Dict[str, Any]]] = None,
        item_page: int = 0,
    ):
        super().__init__(timeout=None)
        self.event_name = event_name
        self.cog = cog
        self.selected_category = selected_category
        self.selected_item = selected_item
        self.session_awarded_history: List[Dict[str, Any]] = session_awarded_history or []
        self.item_page: int = max(0, int(item_page or 0))
        self._item_value_map: Dict[str, str] = {}
        self._pin_page: bool = False
        self._rebuild_components()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_auction_manager(interaction):
            await interaction.response.send_message(
                "❌ This live session panel is restricted to guild officers, wardens, and commanders.",
                ephemeral=True
            )
            return False
        return True

    @staticmethod
    def _build_item_select_value(full_item: str, idx: int, existing_map: Dict[str, str]) -> str:
        if (
            len(full_item) <= 100
            and full_item != "none"
            and not full_item.startswith("itemhash::")
            and full_item not in existing_map
        ):
            return full_item
        digest = hashlib.sha1(f"{idx}:{full_item}".encode("utf-8")).hexdigest()[:16]
        return f"itemhash::{idx}::{digest}"

    def _rebuild_components(self):
        self.clear_items()
        self._item_value_map = {}

        # -----------------------------
        # Row 0 & Row 1: Category Filter Buttons (max 5 buttons per Discord ActionRow)
        # -----------------------------
        categories = [
            ("Card", "Cards", "🎴", 0),
            ("Gear", "Gears", "⚔️", 0),
            ("Relic", "Relics", "🏺", 0),
            ("Chest", "Chests", "📦", 0),
            ("Material", "Materials", "💎", 0),
            ("All", "All", "🌐", 1),
        ]
        for cat_key, cat_label, cat_emoji, cat_row in categories:
            style = discord.ButtonStyle.primary if self.selected_category == cat_key else discord.ButtonStyle.secondary
            btn = discord.ui.Button(
                label=cat_label,
                emoji=cat_emoji,
                style=style,
                row=cat_row,
                custom_id=f"live_cat_{cat_key.lower()}"
            )
            def _bind_filter(k: str):
                async def _cb(interaction: discord.Interaction):
                    await self.filter_callback(interaction, k)
                return _cb
            btn.callback = _bind_filter(cat_key)
            self.add_item(btn)

        # -----------------------------
        # Row 2: Item Dropdown Select (Paginated <= 25 options)
        # -----------------------------
        items = database.get_active_auction_items_dropdown(category=self.selected_category)
        page_size = 25
        total_items = len(items)
        total_pages = max(1, (total_items + page_size - 1) // page_size)

        if items:
            item_names = [it["item"] for it in items]
            for global_idx, it in enumerate(items):
                full_name = it["item"]
                opt_val = self._build_item_select_value(full_name, global_idx, self._item_value_map)
                self._item_value_map[opt_val] = full_name
                # Also map full_name and its 100-char prefix if unambiguous for backward compatibility
                if full_name not in self._item_value_map:
                    self._item_value_map[full_name] = full_name
                prefix_100 = full_name[:100]
                if prefix_100 not in self._item_value_map:
                    self._item_value_map[prefix_100] = full_name

            self.item_page = max(0, min(self.item_page, total_pages - 1))
            if self.selected_item not in item_names:
                start_idx = self.item_page * page_size
                self.selected_item = item_names[start_idx] if start_idx < len(item_names) else item_names[0]
                self.item_page = item_names.index(self.selected_item) // page_size
            elif not self._pin_page:
                self.item_page = item_names.index(self.selected_item) // page_size
            self._pin_page = False

            page_start = self.item_page * page_size
            page_items = items[page_start : page_start + page_size]

            select_options = []
            for local_idx, it in enumerate(page_items):
                global_idx = page_start + local_idx
                full_name = it["item"]
                cat = it.get("category", "")
                c_emoji = (
                    "🎴" if cat == "Card"
                    else "⚔️" if cat == "Gear"
                    else "🏺" if cat == "Relic"
                    else "📦" if cat == "Chest"
                    else "💎" if cat == "Material"
                    else "🏷️"
                )
                lbl = full_name[:100]
                opt_val = (
                    full_name
                    if (len(full_name) <= 100 and full_name != "none" and not full_name.startswith("itemhash::"))
                    else f"itemhash::{global_idx}::{hashlib.sha1(f'{global_idx}:{full_name}'.encode('utf-8')).hexdigest()[:16]}"
                )
                self._item_value_map[opt_val] = full_name
                desc = f"{it['total_units']} unit(s) • {it['bidder_count']} in line"[:100]
                is_default = (full_name == self.selected_item)
                select_options.append(
                    discord.SelectOption(
                        label=lbl,
                        value=opt_val,
                        description=desc,
                        emoji=c_emoji,
                        default=is_default
                    )
                )

            placeholder = (
                f"🎯 Select drop (Page {self.item_page + 1}/{total_pages} • {total_items} items)..."
                if total_pages > 1
                else "🎯 Select drop being auctioned..."
            )
            item_select = discord.ui.Select(
                placeholder=placeholder[:150],
                options=select_options,
                min_values=1,
                max_values=1,
                row=2,
                custom_id="live_item_dropdown"
            )
            async def _select_cb(interaction: discord.Interaction):
                await self.select_callback(interaction, item_select)
            item_select.callback = _select_cb
            self.add_item(item_select)
        else:
            self.selected_item = None
            self.item_page = 0
            dummy_select = discord.ui.Select(
                placeholder="No active pending bids in this category",
                options=[discord.SelectOption(label="No items available", value="none")],
                disabled=True,
                row=2,
                custom_id="live_item_dropdown_empty"
            )
            self.add_item(dummy_select)

        # -----------------------------
        # Row 3: Action Buttons
        # -----------------------------
        has_active_item = self.selected_item is not None
        has_bidders = False
        if has_active_item:
            q = database.get_item_bidders_live_queue(self.selected_item)
            has_bidders = bool(q)

        btn_award = discord.ui.Button(
            label="Award Unit",
            emoji="🏆",
            style=discord.ButtonStyle.success,
            disabled=not (has_active_item and has_bidders),
            row=3,
            custom_id="live_btn_award"
        )
        async def _award_cb(interaction: discord.Interaction):
            await self.award_callback(interaction)
        btn_award.callback = _award_cb
        self.add_item(btn_award)

        btn_pass = discord.ui.Button(
            label="Pass / Skip",
            emoji="⏭️",
            style=discord.ButtonStyle.secondary,
            disabled=not (has_active_item and has_bidders),
            row=3,
            custom_id="live_btn_pass"
        )
        async def _pass_cb(interaction: discord.Interaction):
            await self.pass_callback(interaction)
        btn_pass.callback = _pass_cb
        self.add_item(btn_pass)

        btn_cancel = discord.ui.Button(
            label="Cancel Bid",
            emoji="🗑️",
            style=discord.ButtonStyle.danger,
            disabled=not (has_active_item and has_bidders),
            row=3,
            custom_id="live_btn_cancel"
        )
        async def _cancel_cb(interaction: discord.Interaction):
            await self.cancel_callback(interaction)
        btn_cancel.callback = _cancel_cb
        self.add_item(btn_cancel)

        btn_ffa = discord.ui.Button(
            label="FFA / Vault",
            emoji="🏛️",
            style=discord.ButtonStyle.secondary,
            disabled=not has_active_item,
            row=3,
            custom_id="live_btn_ffa"
        )
        async def _ffa_cb(interaction: discord.Interaction):
            await self.ffa_callback(interaction)
        btn_ffa.callback = _ffa_cb
        self.add_item(btn_ffa)

        btn_refresh = discord.ui.Button(
            label="Refresh",
            emoji="🔄",
            style=discord.ButtonStyle.secondary,
            row=3,
            custom_id="live_btn_refresh"
        )
        async def _refresh_cb(interaction: discord.Interaction):
            await self.refresh_callback(interaction)
        btn_refresh.callback = _refresh_cb
        self.add_item(btn_refresh)

        # -----------------------------
        # Row 4: Dropdown Pagination Controls (when > 25 items)
        # -----------------------------
        if total_pages > 1:
            btn_prev_page = discord.ui.Button(
                label="◀ Prev Drops",
                style=discord.ButtonStyle.secondary,
                disabled=(self.item_page <= 0),
                row=4,
                custom_id="live_btn_prev_page",
            )
            async def _prev_page_cb(interaction: discord.Interaction):
                await self.page_callback(interaction, self.item_page - 1)
            btn_prev_page.callback = _prev_page_cb
            self.add_item(btn_prev_page)

            btn_page_info = discord.ui.Button(
                label=f"Page {self.item_page + 1}/{total_pages} ({total_items} items)",
                style=discord.ButtonStyle.secondary,
                disabled=True,
                row=4,
                custom_id="live_btn_page_info",
            )
            self.add_item(btn_page_info)

            btn_next_page = discord.ui.Button(
                label="Next Drops ▶",
                style=discord.ButtonStyle.secondary,
                disabled=(self.item_page >= total_pages - 1),
                row=4,
                custom_id="live_btn_next_page",
            )
            async def _next_page_cb(interaction: discord.Interaction):
                await self.page_callback(interaction, self.item_page + 1)
            btn_next_page.callback = _next_page_cb
            self.add_item(btn_next_page)

    def build_live_session_embed(self) -> discord.Embed:
        items = database.get_active_auction_items_dropdown(category=self.selected_category)
        cat_display = self.selected_category if self.selected_category != "All" else "All Categories"

        embed = discord.Embed(
            title=f"⚔️ Live Auction Session • {self.event_name}",
            color=0xD4AF37
        )

        header_lines = [
            f"📍 **Event**: `{self.event_name}`",
            f"🏷️ **Filter**: `[{cat_display}]` • **Available Drops**: `{len(items)} items`",
        ]

        current_drop_section = []
        if self.selected_item:
            queue = database.get_item_bidders_live_queue(self.selected_item)
            if queue:
                top = queue[0]
                cat_icon = "🎴" if top.get("category") == "Card" else "⚔️" if top.get("category") == "Gear" else "🏺" if top.get("category") == "Relic" else "📦"
                current_drop_section.append(f"### 🎯 Current Drop: {cat_icon} **{self.selected_item}**")
                current_drop_section.append(f"🏆 **#1 in Line**: <@{top['user_id']}> (**{top['ign']}**)")
                current_drop_section.append(f"📦 **Requested**: Unit `{top['unit_label']}` (Total wanted: `{top['qty_total']}`)")
                current_drop_section.append(f"⏳ **Queued**: `{top['created_at']}`")

                if len(queue) > 1:
                    current_drop_section.append("\n**Next Bidders in Line:**")
                    for idx, b in enumerate(queue[1:5], start=2):
                        current_drop_section.append(f"{idx}. **{b['ign']}** (Unit {b['unit_label']})")
                    if len(queue) > 5:
                        current_drop_section.append(f"*...and {len(queue) - 5} more in line*")
                else:
                    current_drop_section.append("\n*(Only 1 member currently waiting for this item)*")
            else:
                current_drop_section.append(f"### 🎯 Current Drop: **{self.selected_item}**")
                current_drop_section.append("*(No active pending requests remaining for this item)*")
        else:
            current_drop_section.append("### 🎯 Current Drop: *None selected*")
            current_drop_section.append("👉 *Select an item from the dropdown below to view the queue and award loot.*")

        prefix_block = "\n".join(header_lines) + "\n\n" + "\n".join(current_drop_section) + "\n\n"
        history_header = "### 📜 Awarded This Session"

        if self.session_awarded_history:
            formatted_entries = []
            for idx, h in enumerate(self.session_awarded_history, start=1):
                item_disp = str(h.get("item") or "Item")
                if len(item_disp) > 120:
                    item_disp = item_disp[:117] + "..."
                if h.get("winner_uid"):
                    formatted_entries.append(
                        f"{idx}. **{item_disp}** ➔ <@{h['winner_uid']}> (`{h['winner_ign']}`) [{h['unit_label']}] • {h['timestamp']}"
                    )
                else:
                    formatted_entries.append(
                        f"{idx}. **{item_disp}** ➔ **{h['winner_ign']}** • {h['timestamp']}"
                    )

            max_history_budget = max(400, 3850 - len(prefix_block) - len(history_header))
            kept_reversed: List[str] = []
            used_chars = 0
            for entry in reversed(formatted_entries):
                entry_len = len(entry) + 1
                if kept_reversed and (used_chars + entry_len) > max_history_budget:
                    break
                kept_reversed.append(entry)
                used_chars += entry_len

            kept_entries = list(reversed(kept_reversed))
            omitted_count = len(formatted_entries) - len(kept_entries)
            history_lines = [history_header]
            if omitted_count > 0:
                history_lines.append(f"*...{omitted_count} earlier award(s) omitted for display limit*")
            history_lines.extend(kept_entries)
        else:
            history_lines = [history_header, "*No items awarded yet in this session.*"]

        full_desc = prefix_block + "\n".join(history_lines)
        if len(full_desc) > 4000:
            full_desc = full_desc[:3950] + "\n*...session log truncated for display limit*"
        embed.description = full_desc
        embed.set_footer(text="LUNARIS Guild Auction • Automated Ledger")
        return embed

    async def page_callback(self, interaction: discord.Interaction, target_page: int):
        items = database.get_active_auction_items_dropdown(category=self.selected_category)
        page_size = 25
        total_pages = max(1, (len(items) + page_size - 1) // page_size)
        self.item_page = max(0, min(int(target_page), total_pages - 1))
        self._pin_page = True
        page_start = self.item_page * page_size
        if items and page_start < len(items):
            page_item_names = [it["item"] for it in items[page_start : page_start + page_size]]
            if self.selected_item not in page_item_names:
                self.selected_item = page_item_names[0]

        self._rebuild_components()
        embed = self.build_live_session_embed()
        await interaction.response.edit_message(embed=embed, view=self)

    async def filter_callback(self, interaction: discord.Interaction, cat: str):
        self.selected_category = cat
        self.item_page = 0
        items = database.get_active_auction_items_dropdown(category=cat)
        item_names = [it["item"] for it in items]
        if self.selected_item not in item_names:
            self.selected_item = item_names[0] if item_names else None

        self._rebuild_components()
        embed = self.build_live_session_embed()
        await interaction.response.edit_message(embed=embed, view=self)

    async def select_callback(self, interaction: discord.Interaction, select_comp: discord.ui.Select):
        val = select_comp.values[0] if select_comp.values else "none"
        if val == "none":
            await interaction.response.send_message("❌ No valid item selected.", ephemeral=True)
            return

        resolved_item = self._item_value_map.get(val)
        items = database.get_active_auction_items_dropdown(category=self.selected_category)
        active_names = [it["item"] for it in items]

        if not resolved_item and val in active_names:
            resolved_item = val

        if not resolved_item:
            await interaction.response.send_message("❌ Invalid or unrecognized item selection.", ephemeral=True)
            return

        if resolved_item not in active_names:
            self.selected_item = active_names[0] if active_names else None
            self._rebuild_components()
            embed = self.build_live_session_embed()
            await interaction.response.edit_message(embed=embed, view=self)
            try:
                await interaction.followup.send(
                    f"⚠️ **{resolved_item[:80]}** has no remaining pending bids. Refreshed active drop list.",
                    ephemeral=True,
                )
            except Exception:
                pass
            return

        self.selected_item = resolved_item
        self._rebuild_components()
        embed = self.build_live_session_embed()
        await interaction.response.edit_message(embed=embed, view=self)

    async def award_callback(self, interaction: discord.Interaction):
        if not self.selected_item:
            await interaction.response.send_message("❌ No item currently selected.", ephemeral=True)
            return

        queue = database.get_item_bidders_live_queue(self.selected_item)
        if not queue:
            await interaction.response.send_message(f"❌ No pending bidders in queue for **{self.selected_item}**.", ephemeral=True)
            return

        top_bidder = queue[0]
        req_id = top_bidder["request_id"]
        awarded_rec = database.award_auction_unit_direct(
            req_id,
            event_source=self.event_name,
            officer_id=interaction.user.id
        )

        if not awarded_rec:
            await interaction.response.send_message("❌ Failed to award unit. It may have already been awarded or cancelled.", ephemeral=True)
            return

        # Dual-write award status to Supabase with outbox fallback
        asyncio.get_running_loop().run_in_executor(None, _safe_supabase_auction_action, "update_status", req_id, "Awarded")

        now_manila = datetime.now(timezone.utc) + timedelta(hours=8)
        time_str = now_manila.strftime("%I:%M %p")
        self.session_awarded_history.append({
            "item": self.selected_item,
            "winner_ign": top_bidder["ign"],
            "winner_uid": top_bidder["user_id"],
            "unit_label": top_bidder.get("unit_label", "1/1"),
            "timestamp": time_str,
            "event": self.event_name,
        })

        remaining_items = database.get_active_auction_items_dropdown(category=self.selected_category)
        rem_names = [it["item"] for it in remaining_items]
        if self.selected_item not in rem_names:
            self.selected_item = rem_names[0] if rem_names else None

        self._rebuild_components()
        embed = self.build_live_session_embed()
        await interaction.response.edit_message(embed=embed, view=self)

        # B10-F10: Dispatch announcement asynchronously; mark_award_announced is recorded ONLY after channel.send succeeds!
        if self.cog:
            asyncio.create_task(
                self._dispatch_award_announcement(
                    item_name=awarded_rec.get("canonical_item") or awarded_rec.get("item", self.selected_item or "Item"),
                    category=top_bidder.get("category", "Item"),
                    unit_label=top_bidder.get("unit_label", "1/1"),
                    winner_uid=top_bidder["user_id"],
                    winner_ign=top_bidder["ign"],
                    officer_uid=interaction.user.id,
                    fallback_channel=interaction.channel,
                    req_id=req_id
                )
            )

    async def pass_callback(self, interaction: discord.Interaction):
        if not self.selected_item:
            await interaction.response.send_message("❌ No item currently selected.", ephemeral=True)
            return

        queue = database.get_item_bidders_live_queue(self.selected_item)
        if not queue:
            await interaction.response.send_message(f"❌ No pending bidders in queue for **{self.selected_item}**.", ephemeral=True)
            return

        top_bidder = queue[0]
        passed = database.pass_auction_unit_direct(top_bidder["request_id"])
        rotated_units = (passed or {}).get("rotated_units") or ([passed] if passed else [])

        self._rebuild_components()
        embed = self.build_live_session_embed()
        await interaction.response.edit_message(embed=embed, view=self)

        if rotated_units:
            asyncio.get_running_loop().run_in_executor(
                None, _safe_supabase_auction_action, "sync_requests", rotated_units
            )

        if self.cog:
            asyncio.create_task(self.cog.sync_to_sheets())

    async def cancel_callback(self, interaction: discord.Interaction):
        if not self.selected_item:
            await interaction.response.send_message("❌ No item currently selected.", ephemeral=True)
            return

        queue = database.get_item_bidders_live_queue(self.selected_item)
        if not queue:
            await interaction.response.send_message(f"❌ No pending bidders in queue for **{self.selected_item}**.", ephemeral=True)
            return

        top_bidder = queue[0]
        cancelled_units = database.cancel_auction_bid_direct(top_bidder["request_id"])

        self._rebuild_components()
        embed = self.build_live_session_embed()
        await interaction.response.edit_message(embed=embed, view=self)

        for u in cancelled_units:
            req_id = u.get("request_id")
            if req_id:
                asyncio.get_running_loop().run_in_executor(
                    None, _safe_supabase_auction_action, "update_status", req_id, "Cancelled"
                )

        if self.cog:
            asyncio.create_task(self.cog.sync_to_sheets())

    async def ffa_callback(self, interaction: discord.Interaction):
        if not self.selected_item:
            await interaction.response.send_message("❌ No item currently selected.", ephemeral=True)
            return

        now_manila = datetime.now(timezone.utc) + timedelta(hours=8)
        time_str = now_manila.strftime("%I:%M %p")
        item_sent = self.selected_item
        self.session_awarded_history.append({
            "item": item_sent,
            "winner_ign": "Guild Vault / FFA",
            "winner_uid": None,
            "unit_label": "-",
            "timestamp": time_str,
            "event": self.event_name,
        })

        self._rebuild_components()
        embed = self.build_live_session_embed()
        await interaction.response.edit_message(embed=embed, view=self)

        if self.cog:
            asyncio.create_task(
                self._dispatch_ffa_announcement(
                    item_name=item_sent,
                    officer_uid=interaction.user.id,
                    fallback_channel=interaction.channel
                )
            )

    async def refresh_callback(self, interaction: discord.Interaction):
        items = database.get_active_auction_items_dropdown(category=self.selected_category)
        item_names = [it["item"] for it in items]
        if self.selected_item not in item_names:
            self.selected_item = item_names[0] if item_names else None

        self._rebuild_components()
        embed = self.build_live_session_embed()
        await interaction.response.edit_message(embed=embed, view=self)

    async def _dispatch_award_announcement(
        self,
        item_name: str,
        category: str,
        unit_label: str,
        winner_uid: int,
        winner_ign: str,
        officer_uid: int,
        fallback_channel: Any,
        req_id: Optional[str] = None
    ):
        try:
            lock = self.cog._get_award_announce_lock(req_id) if (self.cog and req_id) else None
            if lock is not None:
                await lock.acquire()
            try:
                if self.cog and req_id and self.cog.is_award_announced(req_id):
                    return

                channel_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
                announce_channel = self.cog.bot.get_channel(channel_id) if self.cog else fallback_channel
                if not announce_channel:
                    announce_channel = fallback_channel

                award_embed = discord.Embed(
                    title="🎉 Live Auction Loot Awarded!",
                    description=(
                        f"**Winner:** <@{winner_uid}> (`{winner_ign}`)\n"
                        f"**Item:** **{item_name}** ({category})\n"
                        f"**Event:** **{self.event_name}**\n"
                        f"**Unit:** `{unit_label}`\n"
                        f"**Awarded By:** <@{officer_uid}>"
                    ),
                    color=discord.Color.gold(),
                    timestamp=datetime.now(timezone.utc)
                )
                award_embed.set_footer(text="LUNARIS Guild Auction • Automated Ledger")

                if announce_channel:
                    await announce_channel.send(content=f"🎉 Congratulations <@{winner_uid}>!", embed=award_embed)
                    # B10-F10: Only mark award as announced AFTER announce_channel.send succeeds!
                    if self.cog and req_id:
                        self.cog.mark_award_announced(req_id)

                    next_bid = database.get_next_in_line(item_name, exclude_user_id=winner_uid, exclude_ign=winner_ign)
                    if next_bid:
                        n_uid = next_bid.get("user_id")
                        n_ign = next_bid.get("ign")
                        if n_uid and n_uid != winner_uid:
                            adv_embed = discord.Embed(
                                title="📢 Queue Advancement: You are now #1!",
                                description=(
                                    f"<@{n_uid}> (`{n_ign}`), you have moved to **#1 in line** for **{item_name}**!\n"
                                    f"Prepare your resources for the next drop."
                                ),
                                color=discord.Color.blue(),
                                timestamp=datetime.now(timezone.utc)
                            )
                            adv_embed.set_footer(text="LUNARIS Guild Auction • Queue Position Update")
                            await announce_channel.send(content=f"<@{n_uid}>", embed=adv_embed)
            finally:
                if lock is not None and lock.locked():
                    lock.release()

            if self.cog:
                asyncio.create_task(self.cog.sync_to_sheets())
                if announce_channel:
                    self.cog.trigger_sticky(announce_channel)
        except Exception as e:
            logger.error(f"Error dispatching award announcement: {e}", exc_info=True)
            if self.cog:
                try:
                    asyncio.create_task(self.cog.sync_to_sheets())
                except Exception:
                    pass

    async def _dispatch_ffa_announcement(self, item_name: str, officer_uid: int, fallback_channel: Any):
        try:
            channel_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
            announce_channel = self.cog.bot.get_channel(channel_id) if self.cog else fallback_channel
            if not announce_channel:
                announce_channel = fallback_channel

            ffa_embed = discord.Embed(
                title="🏛️ Item Deposited to Guild Vault / Free-For-All",
                description=(
                    f"**Item:** **{item_name}**\n"
                    f"**Event:** **{self.event_name}**\n"
                    f"**Destination:** Guild Vault / FFA\n"
                    f"**Logged By:** <@{officer_uid}>"
                ),
                color=discord.Color.dark_grey(),
                timestamp=datetime.now(timezone.utc)
            )
            ffa_embed.set_footer(text="LUNARIS Guild Auction • Automated Ledger")
            if announce_channel:
                await announce_channel.send(embed=ffa_embed)
                if self.cog:
                    self.cog.trigger_sticky(announce_channel, delay=3.5)
        except Exception as e:
            logger.error(f"Error dispatching FFA announcement: {e}", exc_info=True)


class GuildAuction(commands.Cog):
    auction_group = app_commands.Group(
        name="auction",
        description="LUNARIS Guild Auction operations"
    )

    @auction_group.command(
        name="live",
        description="Spawn interactive Live Auction Bidding Session control panel"
    )
    @app_commands.describe(event="Active live guild event")
    @app_commands.choices(event=[
        app_commands.Choice(name="Guild League (GL)", value="Guild League (GL)"),
        app_commands.Choice(name="Mirror World", value="Mirror World"),
        app_commands.Choice(name="Hazy Forest", value="Hazy Forest"),
    ])
    async def auction_live(
        self,
        interaction: discord.Interaction,
        event: app_commands.Choice[str]
    ):
        if not is_auction_manager(interaction):
            await interaction.response.send_message(
                "❌ This command is restricted to guild officers, wardens, and commanders.",
                ephemeral=True
            )
            return

        view = LiveAuctionControlView(
            event_name=event.value,
            cog=self,
            selected_category="All"
        )
        embed = view.build_live_session_embed()
        await interaction.response.send_message(embed=embed, view=view)

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._sync_lock = asyncio.Lock()
        self._web_ingest_lock = asyncio.Lock()
        self._sticky_lock = asyncio.Lock()
        self._sync_cooldown_until: float = 0.0
        self._consecutive_transient_sync_failures: int = 0
        self._debounce_sticky_task: Optional[asyncio.Task] = None
        self._self_deleting_sticky_ids: set[int] = set()
        self._announced_award_ids: Dict[str, float] = {}
        self._award_announce_locks: Dict[str, asyncio.Lock] = {}

    def _schedule_task(self, coro) -> Optional[asyncio.Task]:
        try:
            loop = asyncio.get_running_loop()
            return loop.create_task(coro)
        except RuntimeError:
            bot_loop = getattr(self.bot, "loop", None)
            if bot_loop is not None and hasattr(bot_loop, "create_task"):
                return bot_loop.create_task(coro)
            try:
                coro.close()
            except Exception:
                pass
            return None

    def _get_award_announce_lock(self, request_id: str) -> asyncio.Lock:
        key = str(request_id)
        if len(self._award_announce_locks) > 512:
            self._award_announce_locks = {
                k: v for k, v in self._award_announce_locks.items() if v.locked() or k in self._announced_award_ids
            }
        lock = self._award_announce_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._award_announce_locks[key] = lock
        return lock

    def mark_award_announced(self, request_id: str):
        if not request_id:
            return
        now_ts = time.time()
        self._announced_award_ids[str(request_id)] = now_ts
        cutoff = now_ts - 3600
        self._announced_award_ids = {k: v for k, v in self._announced_award_ids.items() if v > cutoff}

    def is_award_announced(self, request_id: str) -> bool:
        if not request_id:
            return False
        now_ts = time.time()
        announced_at = self._announced_award_ids.get(str(request_id))
        if announced_at and (now_ts - announced_at) < 3600:
            return True
        return False

    def cog_unload(self):
        if self.sheet_sync_loop.is_running():
            self.sheet_sync_loop.cancel()
        if self._debounce_sticky_task and not self._debounce_sticky_task.done():
            self._debounce_sticky_task.cancel()
        database.set_setting("guild_auction_last_active_ts", datetime.now(timezone.utc).isoformat())

    async def cog_load(self):
        database.init_auction_tables()
        self.bot.add_view(AuctionQueueView(self))
        if not self.sheet_sync_loop.is_running():
            self.sheet_sync_loop.start()
        asyncio.create_task(self._startup_sequence())

    async def _startup_sequence(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(2)  # Allow other cogs and bot state to settle
        channel_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
        channel = self.bot.get_channel(channel_id)
        if not channel:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except Exception as e:
                logger.error(f"Could not fetch auction channel {channel_id}: {e}")
                return

        # 1. Startup catch-up scan for missed messages
        await self._catch_up_scan(channel)

        # 2. Ensure sticky instructions message is at the bottom
        await self.ensure_sticky(channel)

    async def _catch_up_scan(self, channel: discord.TextChannel, page_size: int = 100, max_pages: int = 20):
        """
        Scans channel messages since last active shutdown to catch up on missed bids
        and reconciles any pending Discord-originated bids whose messages were deleted offline.
        """
        try:
            logger.info("Starting auction channel catch-up scan...")
            sticky_id_str = database.get_setting("guild_auction_sticky_msg_id", "")

            now_utc = datetime.now(timezone.utc)
            last_ts_str = database.get_setting("guild_auction_last_active_ts", "")
            max_lookback = now_utc - timedelta(days=7)
            cutoff = now_utc - timedelta(hours=24)
            if last_ts_str:
                try:
                    parsed_ts = datetime.fromisoformat(last_ts_str.replace("Z", "+00:00"))
                    if parsed_ts.tzinfo is None:
                        parsed_ts = parsed_ts.replace(tzinfo=timezone.utc)
                    else:
                        parsed_ts = parsed_ts.astimezone(timezone.utc)
                    cutoff = max(parsed_ts, max_lookback)
                except Exception:
                    pass

            messages: List[discord.Message] = []
            seen_message_ids: set[int] = set()
            cursor_after: Any = cutoff
            last_scanned_ts: Optional[datetime] = None
            reached_end = False

            for _ in range(max(1, int(max_pages))):
                page_msgs: List[discord.Message] = []
                async for msg in channel.history(limit=page_size, after=cursor_after, oldest_first=True):
                    page_msgs.append(msg)
                    if getattr(msg, "id", None) is not None:
                        seen_message_ids.add(int(msg.id))
                    msg_ts = getattr(msg, "created_at", None)
                    if isinstance(msg_ts, datetime):
                        if msg_ts.tzinfo is None:
                            msg_ts = msg_ts.replace(tzinfo=timezone.utc)
                        else:
                            msg_ts = msg_ts.astimezone(timezone.utc)
                        last_scanned_ts = msg_ts

                    if getattr(msg.author, "bot", False):
                        continue
                    if sticky_id_str and str(msg.id) == sticky_id_str:
                        continue
                    existing = database.get_auction_requests_by_message_id(msg.id)
                    if existing:
                        continue
                    messages.append(msg)

                if len(page_msgs) < page_size:
                    reached_end = True
                    break

                last_msg = page_msgs[-1]
                next_cursor = getattr(last_msg, "created_at", None) or last_msg
                if next_cursor == cursor_after:
                    reached_end = True
                    break
                cursor_after = next_cursor

            processed_count = 0
            last_completed_ts: Optional[datetime] = None
            had_processing_error = False

            for msg in messages:
                try:
                    await self._process_auction_message(msg, is_catchup=True)
                    processed_count += 1
                    msg_ts = getattr(msg, "created_at", None)
                    if isinstance(msg_ts, datetime):
                        last_completed_ts = (
                            msg_ts.replace(tzinfo=timezone.utc)
                            if msg_ts.tzinfo is None
                            else msg_ts.astimezone(timezone.utc)
                        )
                except Exception as proc_err:
                    had_processing_error = True
                    logger.error(f"Error processing catch-up message {getattr(msg, 'id', None)}: {proc_err}")
                    break

            # B10-F08: Reconcile pending Discord-originated bids whose messages were deleted during downtime
            try:
                pending_msg_rows = database.execute_query(
                    """
                    SELECT message_id, MIN(created_at) AS min_created_at
                    FROM auction_requests
                    WHERE status = 'Pending' AND message_id > 0
                    GROUP BY message_id
                    """,
                    fetch_all=True,
                )
                cutoff_utc_str = database.normalize_utc_timestamp(cutoff)
                reconciled_deleted = 0
                for p_row in (pending_msg_rows or []):
                    p_msg_id = int(p_row["message_id"])
                    if p_msg_id in seen_message_ids:
                        continue

                    min_created = database.normalize_utc_timestamp(p_row.get("min_created_at"), fallback="")
                    in_scanned_window = bool(reached_end and min_created and min_created > cutoff_utc_str)
                    if not in_scanned_window:
                        continue
                    confirmed_deleted = False

                    fetch_fn = getattr(channel, "fetch_message", None)
                    if callable(fetch_fn):
                        try:
                            maybe_coro = fetch_fn(p_msg_id)
                            if asyncio.iscoroutine(maybe_coro) or isinstance(maybe_coro, asyncio.Future):
                                await maybe_coro
                            elif in_scanned_window:
                                confirmed_deleted = True
                        except discord.NotFound:
                            confirmed_deleted = True
                        except Exception:
                            if in_scanned_window:
                                confirmed_deleted = True
                    elif in_scanned_window:
                        confirmed_deleted = True

                    if confirmed_deleted:
                        cancelled = database.cancel_auction_requests_by_message_id(p_msg_id)
                        if cancelled > 0:
                            reconciled_deleted += cancelled
                            try:
                                asyncio.get_running_loop().run_in_executor(
                                    None, _safe_supabase_auction_action, "cancel_all", p_msg_id
                                )
                            except Exception:
                                pass

                if reconciled_deleted > 0:
                    logger.info(
                        f"Catch-up reconciliation cancelled {reconciled_deleted} pending unit(s) for offline-deleted messages."
                    )
                    self.bot.loop.create_task(self.sync_to_sheets())
            except Exception as rec_err:
                logger.debug(f"Catch-up deleted-message reconciliation skipped: {rec_err}")

            logger.info(f"Auction catch-up scan completed. Processed {processed_count} unrecorded messages.")
            if reached_end and not had_processing_error:
                database.set_setting("guild_auction_last_active_ts", now_utc.isoformat())
            elif last_completed_ts is not None:
                database.set_setting("guild_auction_last_active_ts", last_completed_ts.isoformat())
            elif not had_processing_error and last_scanned_ts is not None:
                database.set_setting("guild_auction_last_active_ts", last_scanned_ts.isoformat())
        except Exception as e:
            logger.error(f"Error during auction catch-up scan: {e}")

    def build_sticky_embed(self) -> discord.Embed:
        web_url = getattr(config, "WEB_URL", "https://www.lunaris-guild.online").rstrip("/")
        auction_url = f"{web_url}/auction"
        embed = discord.Embed(
            title="LUNARIS GUILD AUCTION REQUESTS",
            description=(
                f"Use the **Guild Auction Website** to view live **Cards**, **Gear**, **Relics**, **Chests**, and **Materials** queues, submit bids, and manage or cancel your active requests:\n"
                f"**{auction_url}**\n\n"
                "### Discord Fallback Template\n"
                "Prefer posting here? Follow the strict 3-line template below (**do not write your IGN** — it is mapped automatically from your Discord account):\n"
                "```yaml\n"
                "Category: Card\n"
                "Item: Orc Hero Card\n"
                "Qty: 2\n\n"
                "Category: Gear\n"
                "Item: Royal Cold Heart\n"
                "Qty: 1\n\n"
                "Category: Relic\n"
                "Item: Luminous Aegis: Divine\n"
                "Qty: 1\n\n"
                "Category: Relic\n"
                "Item: Ymir's Crown: Magic\n"
                "Qty: 1\n\n"
                "Category: Chest\n"
                "Item: Ymir's Radiant Orange Chest\n"
                "Qty: 1\n\n"
                "Category: Material\n"
                "Item: Ymir Crystal\n"
                "Qty: 1\n"
                "```\n"
                "### Rules & Guidelines\n"
                "• **Allowed Categories**: `Gear`, `Card`, `Relic`, `Chest`, `Material` *(All other items are Free-For-All and will not be recorded)*\n"
                "• **Chests & Materials**: Flat (tier-less) — Chests: `Ymir's Radiant Orange Chest`, `Ymir's Amethyst Chest`; Materials: `Ymir Crystal`\n"
                "• **Relics Require Tier**: Must specify tier (e.g. `Luminous Aegis: Divine`, `Blade of Ruin: Divine`, `Eternal Strings: Sage`)\n"
                "• **Ymir Relics**: `Ymir's Crown`, `Ymir's Wings`, `Ymir's Emblem`, and `Ymir's Pendant` accept only the `PHY` or `Magic` tier (e.g. `Ymir's Pendant: PHY`)\n"
                "• **Quantity**: Whole number between `1` and `10` per Discord block (`1`–`5` per website submission).\n"
                "• **Changes & Cancellations**: Editing Discord bid messages is disabled to preserve queue order. Cancel individual items on the website or delete your Discord post to resubmit.\n"
                "• **Limit**: Up to 20 pending units per member."
            ),
            color=0xD4AF37  # Classic gold
        )
        embed.set_footer(text="LUNARIS Guild Auction • Automated Ledger")
        return embed

    def _is_sticky_message(self, message: Any) -> bool:
        """
        Structurally identifies the Guild Auction sticky ledger message by stored ID,
        embed title signature, or persistent auction link/queue button signature.
        Safe even when Discord delivers MESSAGE_CREATE before channel.send() resolves.
        """
        if message is None:
            return False
        msg_id = getattr(message, "id", None)
        if msg_id is not None:
            sticky_id = database.get_setting("guild_auction_sticky_msg_id", "")
            if sticky_id and str(msg_id) == str(sticky_id):
                return True
        for emb in (getattr(message, "embeds", None) or []):
            title_upper = str(getattr(emb, "title", None) or "").upper()
            if "LUNARIS GUILD AUCTION" in title_upper:
                return True
        for row in (getattr(message, "components", None) or []):
            for child in (getattr(row, "children", None) or []):
                cid = str(getattr(child, "custom_id", None) or "")
                url = str(getattr(child, "url", None) or "").rstrip("/")
                if cid.startswith("auction_queue_btn_") or url.endswith("/auction"):
                    return True
        return False

    @staticmethod
    def _is_portal_auction_bot_message(message: Any) -> bool:
        """Returns True if message is a Web Portal auction announcement (award, priority advance, or web bid)."""
        for emb in (getattr(message, "embeds", None) or []):
            footer_obj = getattr(emb, "footer", None)
            footer_text = str(getattr(footer_obj, "text", None) or "").lower()
            title_text = str(getattr(emb, "title", None) or "").lower()
            desc_text = str(getattr(emb, "description", None) or "").lower()
            if (
                "item distribution ledger" in footer_text
                or "member self-service" in footer_text
                or "priority update" in footer_text
                or "(web portal)" in title_text
                or "through the guild portal" in desc_text
            ):
                return True
        return False

    async def _reconcile_portal_auction_event(self):
        """
        Fast-path PostgreSQL -> SQLite reconciliation triggered when a Web Portal auction
        announcement lands in #guild-auction, followed by background Google Sheets export.
        """
        try:
            async with self._web_ingest_lock:
                loop = asyncio.get_running_loop()
                await loop.run_in_executor(None, self._ingest_web_auction_requests_paginated, 50)
        except Exception as err:
            logger.debug(f"Immediate portal auction ingest non-fatal error: {err}")
        self._schedule_task(self.sync_to_sheets())

    def _mark_self_deleting_sticky(self, msg_id: int):
        if len(self._self_deleting_sticky_ids) > 256:
            self._self_deleting_sticky_ids.clear()
        self._self_deleting_sticky_ids.add(int(msg_id))

    async def ensure_sticky(self, channel: discord.TextChannel):
        """
        Maintains a single sticky instructions message at the bottom of the channel.
        Uses send-first, persist-ID-second, delete-old-third ordering with silent=True
        so the channel is never left without a sticky and reposts do not spam push notifications.
        """
        async with self._sticky_lock:
            try:
                bot_uid = getattr(self.bot.user, "id", None)

                # 1. Check if the most recent message in the channel is ALREADY the sticky with the website link button
                last_msgs = [m async for m in channel.history(limit=1)]
                if (
                    last_msgs
                    and getattr(last_msgs[0].author, "id", None) == bot_uid
                    and self._is_sticky_message(last_msgs[0])
                ):
                    expected_url = f"{getattr(config, 'WEB_URL', 'https://www.lunaris-guild.online').rstrip('/')}/auction"
                    all_children = [
                        child
                        for row in (last_msgs[0].components or [])
                        for child in (getattr(row, "children", None) or [])
                    ]
                    is_current_website_sticky = (
                        len(all_children) == 1
                        and str(getattr(all_children[0], "url", None) or "").rstrip("/") == expected_url
                        and getattr(all_children[0], "emoji", None) is None
                        and str(getattr(all_children[0], "label", None) or "") == "Open Guild Auction Website"
                    )
                    if is_current_website_sticky:
                        database.set_setting("guild_auction_sticky_msg_id", str(last_msgs[0].id))
                        return
                    # Upgrade legacy 4-button sticky in-place to the clean website link button
                    await last_msgs[0].edit(embed=self.build_sticky_embed(), view=AuctionQueueView(self))
                    database.set_setting("guild_auction_sticky_msg_id", str(last_msgs[0].id))
                    return

                prev_sticky_raw = database.get_setting("guild_auction_sticky_msg_id", "")
                prev_sticky_id = int(prev_sticky_raw) if (prev_sticky_raw and str(prev_sticky_raw).isdigit()) else None

                # 2. Send fresh silent sticky FIRST so #guild-auction never has a zero-sticky gap
                embed = self.build_sticky_embed()
                view = AuctionQueueView(self)
                new_msg = await channel.send(embed=embed, view=view, silent=True)
                new_msg_id = getattr(new_msg, "id", None)
                database.set_setting("guild_auction_sticky_msg_id", str(new_msg_id))

                deleted_ids: set[int] = set()

                # 3. Directly delete tracked previous sticky ID (covers >40 message bursts)
                if prev_sticky_id is not None and prev_sticky_id != new_msg_id:
                    self._mark_self_deleting_sticky(prev_sticky_id)
                    get_partial = getattr(channel, "get_partial_message", None)
                    if callable(get_partial):
                        try:
                            partial_msg = get_partial(prev_sticky_id)
                            del_fn = getattr(partial_msg, "delete", None)
                            if callable(del_fn):
                                maybe_coro = del_fn()
                                if asyncio.iscoroutine(maybe_coro) or isinstance(maybe_coro, asyncio.Future):
                                    await maybe_coro
                                    deleted_ids.add(prev_sticky_id)
                        except (discord.NotFound, discord.Forbidden):
                            deleted_ids.add(prev_sticky_id)
                        except Exception:
                            pass

                # 4. Sweep recent channel history as an orphan safety net (excluding new_msg_id)
                async for old_msg in channel.history(limit=40):
                    old_id = getattr(old_msg, "id", None)
                    if old_id is None or old_id == new_msg_id or old_id in deleted_ids:
                        continue
                    if getattr(old_msg.author, "id", None) == bot_uid and old_msg.embeds:
                        if "LUNARIS GUILD AUCTION" in (old_msg.embeds[0].title or "").upper():
                            try:
                                self._mark_self_deleting_sticky(int(old_id))
                                await old_msg.delete()
                                deleted_ids.add(int(old_id))
                            except Exception:
                                pass
            except Exception as e:
                logger.error(f"Error ensuring auction sticky message: {e}")

    def trigger_sticky(self, channel: discord.TextChannel, delay: float = 8.0):
        """Debounced trigger to repost sticky at bottom after message activity."""
        if self._debounce_sticky_task and not self._debounce_sticky_task.done():
            self._debounce_sticky_task.cancel()

        wait_seconds = max(0.0, float(delay))

        async def _debounced():
            try:
                if wait_seconds > 0:
                    await asyncio.sleep(wait_seconds)
                await self.ensure_sticky(channel)
            except asyncio.CancelledError:
                pass

        self._debounce_sticky_task = self._schedule_task(_debounced())

    def _resolve_member_identity(self, member: discord.Member) -> tuple[Optional[str], str]:
        """Resolves registered IGN for a Discord member from local SQLite."""
        m_data = database.get_member_by_user_id(member.id)
        if not m_data or not m_data.get("ign") or m_data.get("user_id") == 0:
            return None, ""
        return m_data["ign"].strip(), ""

    async def _resolve_member_identity_async(self, member: discord.Member) -> tuple[Optional[str], str]:
        """Resolves registered IGN from SQLite, falling back off-loop to Supabase and caching locally."""
        ign, team = self._resolve_member_identity(member)
        if ign:
            return ign, team
        try:
            sb_mem = await asyncio.to_thread(get_active_member_by_discord_id, str(member.id))
            sb_ign = str((sb_mem or {}).get("ign") or "").strip()
            if sb_ign:
                try:
                    database.set_setting(f"user_ign_map_{member.id}", sb_ign)
                except Exception as cache_err:
                    logger.debug(f"Could not write-through cache IGN for {member.id}: {cache_err}")
                return sb_ign, ""
        except Exception as sb_err:
            logger.debug(f"Supabase fallback IGN lookup failed for {member.id}: {sb_err}")
        return None, ""

    async def _process_auction_message(self, message: discord.Message, is_catchup: bool = False):
        """Processes a new auction request message."""
        ign, team = await self._resolve_member_identity_async(message.author)
        
        # 1. Check if member is registered in the guild roster
        if not ign:
            if is_catchup:
                return
            try:
                await message.add_reaction("❌")
            except Exception:
                pass
            job_channel = getattr(config, "JOB_AND_NAME_CHANGE_CHANNEL_ID", 1556069573168726096)
            try:
                await message.channel.send(
                    f"❌ {message.author.mention} Your Discord account is not yet linked to an approved IGN in our guild roster.\n"
                    f"Please register or update your IGN in <#{job_channel}> first before posting auction requests.",
                    allowed_mentions=discord.AllowedMentions.none(),
                    delete_after=30
                )
            except Exception as e:
                logger.warning(f"Could not send unmapped warning: {e}")
            self.trigger_sticky(message.channel)
            return

        # 2. Strict parser execution
        res = parse_auction_post(message.content)
        if not res.is_valid:
            if is_catchup:
                return
            try:
                await message.add_reaction("❌")
            except Exception:
                pass
            try:
                await message.channel.send(
                    f"❌ {message.author.mention} **Invalid auction format**: {res.error_message}\n"
                    f"*Please copy and use the template format pinned in the instructions below.*",
                    allowed_mentions=discord.AllowedMentions.none(),
                    delete_after=30
                )
            except Exception as e:
                logger.warning(f"Could not send parse error: {e}")
            self.trigger_sticky(message.channel)
            return

        # 3. Abuse guard: max 20 pending units
        total_requested_units = sum(item.qty for item in res.items)
        pending_count = database.get_pending_units_count(message.author.id)
        if pending_count + total_requested_units > 20:
            if is_catchup:
                return
            try:
                await message.add_reaction("⚠️")
            except Exception:
                pass
            try:
                await message.channel.send(
                    f"⚠️ {message.author.mention} You currently have **{pending_count}** pending units. "
                    f"Requesting **{total_requested_units}** more units exceeds the limit of 20 pending units.\n"
                    f"*Please wait for earlier requests to be awarded or delete unneeded requests.*",
                    allowed_mentions=discord.AllowedMentions.none(),
                    delete_after=30
                )
            except Exception as e:
                logger.warning(f"Could not send abuse guard warning: {e}")
            self.trigger_sticky(message.channel)
            return

        # 4. Construct unit records (one row per unit)
        # Store created_at in canonical UTC ('%Y-%m-%d %H:%M:%S') so Discord, Web, and Fair-Share Rotation sort identically
        timestamp_str = database.normalize_utc_timestamp(message.created_at)

        units = []
        for b_idx, item_req in enumerate(res.items, start=1):
            for u_idx in range(1, item_req.qty + 1):
                req_id = f"{message.id}-{b_idx}-{u_idx}"
                unit_label = f"{u_idx}/{item_req.qty}"
                units.append({
                    "request_id": req_id,
                    "message_id": message.id,
                    "user_id": message.author.id,
                    "ign": ign,
                    "team": team,
                    "category": item_req.category,
                    "item": item_req.item,
                    "canonical_item": item_req.canonical_item,
                    "unit_label": unit_label,
                    "qty_total": item_req.qty,
                    "status": "Pending",
                    "message_link": message.jump_url,
                    "created_at": timestamp_str,
                    "sheet_synced": 0
                })

        # Check for duplicate pending items
        active_bids = database.get_user_active_bids(message.author.id, ign=ign)
        active_items = {b["display_item"].lower(): b for b in active_bids}
        duplicate_items = []
        for item_req in res.items:
            c_name = (item_req.canonical_item or item_req.item).lower()
            if c_name in active_items:
                duplicate_items.append(item_req.canonical_item or item_req.item)

        # Save to SQLite
        database.save_auction_request_units(units)

        # Dual-write to Supabase with outbox fallback
        asyncio.get_running_loop().run_in_executor(None, _safe_supabase_auction_action, "sync_requests", units)

        # React with success
        try:
            # Clear ❌ if present from previous attempts
            await message.remove_reaction("❌", self.bot.user)
        except Exception:
            pass
        try:
            await message.add_reaction("✅")
        except Exception:
            pass

        # Inform member if they already had an active bid for any of these items
        if duplicate_items and not is_catchup:
            try:
                dup_str = ", ".join(f"`{d}`" for d in duplicate_items)
                await message.reply(
                    f"ℹ️ {message.author.mention} Note: You already had an active pending bid for {dup_str}. "
                    f"Your new bid was added to the queue! If you intended to replace your earlier request, use **📋 My Bids** to cancel it or delete your earlier message.",
                    delete_after=15,
                    mention_author=False
                )
            except Exception:
                pass

        # Trigger immediate background sync to Google Sheets
        self.bot.loop.create_task(self.sync_to_sheets())

        if not is_catchup:
            self.trigger_sticky(message.channel)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        target_channel_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
        if message.channel.id != target_channel_id:
            return
        if not getattr(config, "ENABLE_GUILD_AUCTION", True):
            return
        if message.author.bot:
            if self._is_sticky_message(message):
                return
            if "Bid message edits are disabled" in (getattr(message, "content", "") or ""):
                return
            if self._is_portal_auction_bot_message(message):
                self._schedule_task(self._reconcile_portal_auction_event())
            self.trigger_sticky(message.channel, delay=3.5)
            return

        await self._process_auction_message(message)

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent):
        target_channel_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
        if payload.channel_id != target_channel_id:
            return

        sticky_id = database.get_setting("guild_auction_sticky_msg_id", "")
        if sticky_id and str(payload.message_id) == sticky_id:
            return

        channel = self.bot.get_channel(payload.channel_id)
        if not channel:
            try:
                channel = await self.bot.fetch_channel(payload.channel_id)
            except Exception:
                return

        try:
            message = await channel.fetch_message(payload.message_id)
        except Exception:
            return

        if message.author.bot:
            return

        # Message editing is strictly disabled to prevent queue jumping and unfair line cutting.
        try:
            await message.add_reaction("⚠️")
        except Exception:
            pass

        try:
            await channel.send(
                f"⚠️ {message.author.mention} **Bid message edits are disabled. Please submit a new bid or cancel.**\n"
                f"If you wish to change your request or fix an error, please **delete** this message and post a new bid (you will be placed at the current end of the queue).",
                delete_after=20
            )
        except Exception:
            pass

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent):
        target_channel_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
        if payload.channel_id != target_channel_id:
            return

        if int(payload.message_id) in self._self_deleting_sticky_ids:
            self._self_deleting_sticky_ids.discard(int(payload.message_id))
            return

        # If sticky message was deleted externally by an admin, clear reference and recreate
        sticky_id = database.get_setting("guild_auction_sticky_msg_id", "")
        if sticky_id and str(payload.message_id) == sticky_id:
            database.set_setting("guild_auction_sticky_msg_id", "")
            channel = self.bot.get_channel(payload.channel_id)
            if channel:
                self.trigger_sticky(channel, delay=2.0)
            return

        # Cancel pending units in SQLite (preserves any units already Awarded)
        cancelled_count = database.cancel_auction_requests_by_message_id(payload.message_id)
        if cancelled_count > 0:
            logger.info(f"Cancelled {cancelled_count} auction units for deleted message {payload.message_id}")
            asyncio.get_running_loop().run_in_executor(None, _safe_supabase_auction_action, "cancel_all", payload.message_id)
            self._schedule_task(self.sync_to_sheets())

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent):
        target_channel_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
        if payload.channel_id != target_channel_id:
            return

        raw_ids = getattr(payload, "message_ids", None) or set()
        if not raw_ids:
            return

        sticky_id = database.get_setting("guild_auction_sticky_msg_id", "")
        str_ids = {str(mid) for mid in raw_ids if int(mid) not in self._self_deleting_sticky_ids}
        for mid in list(raw_ids):
            self._self_deleting_sticky_ids.discard(int(mid))
        if sticky_id and sticky_id in str_ids:
            database.set_setting("guild_auction_sticky_msg_id", "")
            channel = self.bot.get_channel(payload.channel_id)
            if channel:
                self.trigger_sticky(channel, delay=2.0)

        total_cancelled = 0
        for mid in sorted(int(m) for m in raw_ids):
            if sticky_id and str(mid) == sticky_id:
                continue
            cancelled_count = database.cancel_auction_requests_by_message_id(mid)
            if cancelled_count > 0:
                total_cancelled += cancelled_count
                logger.info(f"Bulk delete: Cancelled {cancelled_count} auction units for deleted message {mid}")
                try:
                    asyncio.get_running_loop().run_in_executor(None, _safe_supabase_auction_action, "cancel_all", mid)
                except Exception:
                    pass

        if total_cancelled > 0:
            self.bot.loop.create_task(self.sync_to_sheets())

    @tasks.loop(seconds=15)
    async def sheet_sync_loop(self):
        """Periodic background task ensuring Google Sheet stays synced with SQLite."""
        await self.sync_to_sheets()

    @sheet_sync_loop.before_loop
    async def before_sheet_sync(self):
        try:
            await self.bot.wait_until_ready()
        except Exception:
            pass

    def _ingest_web_auction_requests_paginated(self, page_size: int = 50, force_full: bool = False) -> int:
        """
        Paginates through Supabase web auction requests (and remote status updates) using
        keyset cursor pagination with a high-water mark so idle ticks return 0 rows instead
        of re-fetching the full table, with a 60-minute safety full resync.
        """
        total_ingested = 0
        now_mono = time.monotonic()
        last_full = getattr(self, "_web_ingest_last_full_ts", 0.0)
        hwm_ts = getattr(self, "_web_ingest_hwm_ts", None)
        hwm_id = getattr(self, "_web_ingest_hwm_id", None)

        do_full_resync = force_full or not hwm_ts or (now_mono - last_full) >= 3600.0
        cursor_ts: Optional[str] = None if do_full_resync else hwm_ts
        cursor_id: Optional[str] = None if do_full_resync else hwm_id
        max_pages = 20

        for _ in range(max_pages):
            used_cursor_call = False
            try:
                batch = fetch_pending_web_auction_requests(
                    page_size,
                    after_updated_at=cursor_ts,
                    after_request_id=cursor_id,
                    include_status_updates=True,
                )
                used_cursor_call = True
            except TypeError:
                # Backward-compatible fallback for mocks accepting only (limit)
                batch = fetch_pending_web_auction_requests(page_size)

            if not batch:
                break

            ingested = database.insert_web_auction_requests_if_missing(batch)
            total_ingested += int(ingested or 0)

            last_row = batch[-1]
            raw_ts = last_row.get("updated_at") or last_row.get("created_at")
            next_ts = raw_ts.isoformat() if hasattr(raw_ts, "isoformat") else str(raw_ts or "")
            next_id = str(last_row.get("request_id") or "")

            if used_cursor_call and next_ts:
                self._web_ingest_hwm_ts = next_ts
                self._web_ingest_hwm_id = next_id

            if not used_cursor_call or len(batch) < page_size:
                break

            if not next_ts or (next_ts == cursor_ts and next_id == cursor_id):
                break
            cursor_ts, cursor_id = next_ts, next_id

        if do_full_resync:
            self._web_ingest_last_full_ts = now_mono

        return total_ingested

    async def sync_to_sheets(self):
        """Synchronizes unsynced auction units and checks for officer Status updates in Google Sheet."""
        if self._sync_lock.locked():
            return
        if time.monotonic() < getattr(self, "_sync_cooldown_until", 0.0):
            return

        async with self._sync_lock:
            try:
                loop = asyncio.get_running_loop()
                # 0. Ingest pending web-originated auction requests from Supabase into local SQLite
                try:
                    await loop.run_in_executor(None, self._ingest_web_auction_requests_paginated, 50)
                except Exception as web_err:
                    logger.debug(f"Web auction ingest non-fatal error: {web_err}")

                unsynced = database.get_unsynced_auction_requests(limit=50)
                tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
                
                # Run blocking gspread calls in executor
                result = await loop.run_in_executor(None, self._sync_sheets_worker, unsynced, tab_name)

                self._consecutive_transient_sync_failures = 0
                self._sync_cooldown_until = 0.0

                if result and result.get("changes_detected"):
                    # 1. Trigger immediate sticky embed refresh in auction channel
                    channel_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
                    channel = self.bot.get_channel(channel_id)
                    if channel:
                        self.trigger_sticky(channel)

                    # 2. Dispatch notifications for any newly awarded units
                    for unit in result.get("awarded_units", []):
                        self.bot.loop.create_task(self._notify_awarded_unit(unit))
            except Exception as e:
                retryable, status_code, retry_after = classify_sheets_exception(e)
                is_transient_sheets_err = retryable and (
                    status_code in (429, 500, 502, 503, 504)
                    or "429" in str(e)
                    or "quota" in str(e).lower()
                )
                if is_transient_sheets_err:
                    self._consecutive_transient_sync_failures = getattr(self, "_consecutive_transient_sync_failures", 0) + 1
                    cooldown_sec = (
                        min(120.0, float(retry_after))
                        if retry_after and float(retry_after) > 0
                        else min(120.0, 30.0 * (2 ** min(2, self._consecutive_transient_sync_failures - 1)))
                    )
                    self._sync_cooldown_until = time.monotonic() + cooldown_sec
                    msg = (
                        f"Transient Google Sheets error in auction sheet sync "
                        f"(attempt {self._consecutive_transient_sync_failures}, cooling down {cooldown_sec:.0f}s): {e}"
                    )
                    if self._consecutive_transient_sync_failures >= 3:
                        logger.error(msg)
                    else:
                        logger.warning(msg)
                else:
                    self._consecutive_transient_sync_failures = 0
                    logger.error(f"Error in auction sheet sync: {e}")

    async def _notify_awarded_unit(self, unit: Dict[str, Any]):
        """Notifies the winning member and advances the queue when an item is marked Awarded in Google Sheets."""
        try:
            req_id = unit.get("request_id")
            if req_id:
                asyncio.get_running_loop().run_in_executor(None, _safe_supabase_auction_action, "update_status", req_id, "Awarded")

            lock = self._get_award_announce_lock(req_id) if req_id else None
            if lock is not None:
                await lock.acquire()
            try:
                if req_id and self.is_award_announced(req_id):
                    logger.info(f"Award notification for {req_id} already announced in live session. Suppressing duplicate.")
                    return

                user_id = unit.get("user_id")
                ign = unit.get("ign", "Member")
                item_name = unit.get("canonical_item") or unit.get("item", "Item")
                category = unit.get("category", "Auction")

                channel_id = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
                channel = self.bot.get_channel(channel_id)

                # 1. Post announcement embed in #guild-auction channel
                if channel:
                    embed = discord.Embed(
                        title="🎉 Auction Loot Awarded!",
                        description=(
                            f"**Winner:** <@{user_id}> (`{ign}`)\n"
                            f"**Item:** **{item_name}** ({category})\n"
                            f"**Status:** Officially **Awarded** by Officers."
                        ),
                        color=discord.Color.gold(),
                        timestamp=datetime.now(timezone.utc),
                    )
                    embed.set_footer(text="LUNARIS Guild Auction • Automated Ledger")
                    await channel.send(embed=embed)
                    if req_id:
                        self.mark_award_announced(req_id)

                    # 2. Check if there is a next person in line (#1)
                    next_bid = database.get_next_in_line(item_name, exclude_user_id=user_id, exclude_ign=ign)
                    if next_bid:
                        next_uid = next_bid.get("user_id")
                        next_ign = next_bid.get("ign")
                        if next_uid and next_uid != user_id:
                            next_embed = discord.Embed(
                                title="📢 Queue Advancement: You are now #1!",
                                description=(
                                    f"<@{next_uid}> (`{next_ign}`), you have moved to **#1 in line** for **{item_name}**!\n"
                                    f"Prepare your resources for the next drop."
                                ),
                                color=discord.Color.blue(),
                                timestamp=datetime.now(timezone.utc),
                            )
                            next_embed.set_footer(text="LUNARIS Guild Auction • Queue Position Update")
                            await channel.send(content=f"<@{next_uid}>", embed=next_embed)

                    self.trigger_sticky(channel, delay=3.5)
            finally:
                if lock is not None and lock.locked():
                    lock.release()
        except Exception as e:
            logger.error(f"Error notifying awarded unit: {e}", exc_info=True)

    def _sync_sheets_worker(self, unsynced: List[Dict[str, Any]], tab_name: str) -> Dict[str, Any]:
        gc = ss.get_gspread_client()
        sh = pace_sheets_api_call(gc.open_by_key, config.MASTER_ROSTER_SHEET_ID)
        ws = pace_sheets_api_call(sh.worksheet, tab_name)

        all_values = pace_sheets_api_call(ws.get_all_values)
        if not all_values:
            return {"changes_detected": False, "awarded_units": [], "quarantined_duplicates": []}

        changes_detected = False
        awarded_units = []
        quarantined_duplicates: List[Dict[str, Any]] = []
        supabase_status_updates: List[Tuple[str, str]] = []

        VALID_OFFICER_STATUSES = {
            "awarded": "Awarded",
            "cancelled": "Cancelled",
            "cancelled (left guild)": "Cancelled (Left Guild)",
            "cancelled (removed from sheet)": "Cancelled (Removed from Sheet)",
            "passed": "Passed",
            "declined": "Declined",
            "on hold": "On Hold",
            "hold": "On Hold",
            "pending": "Pending",
        }

        # Map existing sheet rows by Request ID (Column G, index 6)
        # Note: all_values is 0-indexed; row_idx in sheet is 1-indexed (all_values[0] is row 1)
        existing_sheet_map: Dict[str, int] = {}
        for r_i, row in enumerate(all_values[1:], start=2):
            if len(row) > 6 and row[6]:
                req_id_val = row[6].strip()
                if not req_id_val:
                    continue

                # B10-F09: Quarantine duplicate or synthetic -dup Request IDs on the sheet
                # rather than rewriting them as -dup{row} and ingesting phantom bids into SQLite.
                if req_id_val in existing_sheet_map or "-dup" in req_id_val:
                    logger.warning(
                        f"Duplicate or synthetic Request ID '{req_id_val}' detected on sheet row {r_i} "
                        f"(first seen on row {existing_sheet_map.get(req_id_val, 'N/A')}). Quarantining and skipping row."
                    )
                    quarantined_duplicates.append({"row": r_i, "request_id": req_id_val})
                    continue

                existing_sheet_map[req_id_val] = r_i

                # Reverse sync: Ingest officer status updates from Column F
                raw_sheet_status = row[5].strip() if len(row) > 5 else ""
                norm_status = VALID_OFFICER_STATUSES.get(raw_sheet_status.lower())
                if not norm_status and "cancel" in raw_sheet_status.lower():
                    norm_status = "Cancelled (Left Guild)" if "left" in raw_sheet_status.lower() else "Cancelled"
                db_record = database.get_auction_request_by_id(req_id_val)

                if db_record:
                    # 1. Reverse sync Status (Column F)
                    if norm_status and db_record.get("status") != norm_status:
                        # Guard in-flight local SQLite records:
                        # If sheet_synced == 0, SQLite holds an unsynced local change waiting to be pushed to the sheet.
                        # Never let stale sheet data overwrite local SQLite!
                        if db_record.get("sheet_synced") == 0:
                            pass
                        elif db_record.get("status") == "Awarded" and norm_status != "Awarded":
                            # Never downgrade an already-Awarded local record back to Pending/Cancelled from stale sheet
                            pass
                        else:
                            old_status = db_record.get("status")
                            if norm_status == "Awarded" and old_status != "Awarded":
                                # B10-F06: Route sheet awards through award_auction_unit_direct so
                                # Fair-Share Queue Rotation atomically rotates remaining pending units!
                                awarded_rec = database.award_auction_unit_direct(
                                    req_id_val,
                                    event_source="Google Sheet",
                                    sheet_synced=1,
                                    allow_on_hold=True,
                                )
                                if awarded_rec:
                                    changes_detected = True
                                    awarded_units.append(awarded_rec)
                                    supabase_status_updates.append((req_id_val, "Awarded"))
                                    logger.info(
                                        f"Reverse sync: Request {req_id_val} status changed '{old_status}' -> 'Awarded' "
                                        f"with Fair-Share Queue Rotation based on Google Sheet."
                                    )
                            elif norm_status == "Passed" and old_status == "Pending":
                                passed_rec = database.pass_auction_unit_direct(req_id_val)
                                if passed_rec:
                                    changes_detected = True
                                    logger.info(f"Reverse sync: Request {req_id_val} passed and rotated based on Google Sheet.")
                            else:
                                database.update_auction_request_status(req_id_val, norm_status, sheet_synced=1)
                                changes_detected = True
                                supabase_status_updates.append((req_id_val, norm_status))
                                logger.info(f"Reverse sync: Request {req_id_val} status changed '{old_status}' -> '{norm_status}' based on Google Sheet.")

                    # 2. Reverse sync Item Name (Column D) and Category (Column C)
                    raw_sheet_item = row[3].strip() if len(row) > 3 else ""
                    raw_sheet_cat = row[2].strip() if len(row) > 2 else ""
                    if raw_sheet_item and db_record.get("sheet_synced") != 0:
                        norm_cat = database.normalize_auction_category(raw_sheet_cat) or db_record.get("category", "")
                        canon_item = canonicalize_item_name(raw_sheet_item, norm_cat)
                        curr_canon = db_record.get("canonical_item") or db_record.get("item") or ""
                        curr_cat = db_record.get("category") or ""
                        if canon_item.lower() != curr_canon.lower() or (norm_cat and norm_cat.lower() != curr_cat.lower()):
                            database.update_auction_request_item(req_id_val, raw_sheet_item, canon_item, norm_cat)
                            changes_detected = True
                            logger.info(f"Reverse sync: Request {req_id_val} item/category changed '{curr_canon}' ({curr_cat}) -> '{canon_item}' ({norm_cat}) based on Google Sheet.")

                    # 3. Reverse sync Bidder IGN (Column B) when member was renamed on sheet,
                    #    WHILE guarding against reverting a newer authoritative rename in SQLite!
                    raw_sheet_ign = row[1].strip() if len(row) > 1 else ""
                    local_db_ign = (db_record.get("ign") or "").strip()
                    if raw_sheet_ign and db_record.get("sheet_synced") != 0 and raw_sheet_ign != local_db_ign:
                        local_is_authoritative_rename = False
                        try:
                            rec_uid = int(db_record.get("user_id") or 0)
                            if rec_uid > 0:
                                mapped_ign = (database.get_setting(f"user_ign_map_{rec_uid}") or "").strip()
                                if mapped_ign and mapped_ign.lower() == local_db_ign.lower() and raw_sheet_ign.lower() != mapped_ign.lower():
                                    local_is_authoritative_rename = True
                                else:
                                    prof_row = database.execute_query(
                                        "SELECT ign, previous_ign FROM member_profiles WHERE user_id = ? LIMIT 1",
                                        (rec_uid,),
                                        fetch_one=True,
                                    )
                                    if isinstance(prof_row, dict) and (prof_row.get("ign") or "").strip().lower() == local_db_ign.lower():
                                        local_is_authoritative_rename = True
                            if not local_is_authoritative_rename and local_db_ign:
                                alias_row = database.execute_query(
                                    """
                                    SELECT ign FROM member_profiles
                                    WHERE LOWER(TRIM(ign)) = LOWER(TRIM(?))
                                      AND LOWER(TRIM(COALESCE(previous_ign, ''))) = LOWER(TRIM(?))
                                      AND NOT EXISTS (
                                          SELECT 1 FROM member_profiles mp2
                                          WHERE LOWER(TRIM(mp2.ign)) = LOWER(TRIM(?))
                                      )
                                    LIMIT 1
                                    """,
                                    (local_db_ign, raw_sheet_ign, raw_sheet_ign),
                                    fetch_one=True,
                                )
                                if isinstance(alias_row, dict) and alias_row.get("ign"):
                                    local_is_authoritative_rename = True
                        except Exception:
                            local_is_authoritative_rename = False

                        if local_is_authoritative_rename:
                            # Stale Google Sheet Col B detected after rename: dirty sheet_synced=0 to push forward!
                            if norm_status in ("Pending", "On Hold"):
                                database.execute_query(
                                    "UPDATE auction_requests SET sheet_synced = 0 WHERE request_id = ?",
                                    (req_id_val,),
                                    commit=True,
                                )
                                changes_detected = True
                                logger.info(
                                    f"Forward-heal queued: Sheet Col B for {req_id_val} holds stale IGN '{raw_sheet_ign}'; "
                                    f"preserving authoritative '{local_db_ign}' and syncing forward."
                                )
                        else:
                            database.execute_query(
                                "UPDATE auction_requests SET ign = ? WHERE request_id = ?",
                                (raw_sheet_ign, req_id_val),
                                commit=True,
                            )
                            changes_detected = True
                            logger.info(
                                f"Reverse sync: Request {req_id_val} IGN updated '{local_db_ign}' -> '{raw_sheet_ign}' based on Google Sheet."
                            )

                elif not db_record and norm_status in ("Pending", "Awarded", "On Hold"):
                    # Missing record from sheet: reconstruct and ingest into SQLite
                    raw_sheet_item = row[3].strip() if len(row) > 3 else ""
                    raw_sheet_cat = row[2].strip() if len(row) > 2 else "Card"
                    raw_sheet_ign = row[1].strip() if len(row) > 1 else ""
                    raw_sheet_unit = row[4].strip() if len(row) > 4 else "1/1"
                    raw_sheet_link = row[7].strip() if len(row) > 7 else ""
                    raw_sheet_time = row[0].strip() if len(row) > 0 else datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                    normalized_sheet_time = database.normalize_utc_timestamp(raw_sheet_time)

                    parts = req_id_val.split("-")
                    msg_id_val = int(parts[0]) if parts and parts[0].isdigit() else 0

                    user_row = database.execute_query(
                        "SELECT user_id FROM member_profiles WHERE LOWER(ign) = LOWER(?) UNION SELECT user_id FROM applications WHERE LOWER(ign) = LOWER(?) LIMIT 1;",
                        (raw_sheet_ign, raw_sheet_ign),
                        fetch_one=True
                    )
                    uid_val = user_row.get("user_id") if user_row else 0

                    norm_cat = database.normalize_auction_category(raw_sheet_cat) or "Card"
                    canon_item = canonicalize_item_name(raw_sheet_item, norm_cat)

                    unit_dict = {
                        "request_id": req_id_val,
                        "message_id": msg_id_val,
                        "user_id": uid_val,
                        "ign": raw_sheet_ign,
                        "category": norm_cat,
                        "item": raw_sheet_item,
                        "canonical_item": canon_item,
                        "unit_label": raw_sheet_unit,
                        "qty_total": 1,
                        "status": norm_status,
                        "message_link": raw_sheet_link,
                        "created_at": normalized_sheet_time,
                        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                        "sheet_synced": 1
                    }
                    database.save_auction_request_units([unit_dict])
                    changes_detected = True
                    logger.info(f"Reverse sync: Ingested missing request {req_id_val} for '{raw_sheet_ign}' ({canon_item}) from Google Sheet.")


        # Check for soft deletions (rows deleted directly from the sheet by officers)
        all_pending_db = database.get_all_pending_synced_auction_requests()
        for pending_rec in all_pending_db:
            if pending_rec["request_id"] not in existing_sheet_map and int(pending_rec.get("sheet_synced") or 0) == 1:
                database.update_auction_request_status(pending_rec["request_id"], "Cancelled (Removed from Sheet)", sheet_synced=1)
                supabase_status_updates.append((pending_rec["request_id"], "Cancelled (Removed from Sheet)"))
                changes_detected = True
                logger.info(f"Soft-delete: Request {pending_rec['request_id']} was removed from Google Sheet. Marked Cancelled.")

        # Periodic ghost bid flush (on first cycle and every 4 cycles / ~1 min)
        self._sync_cycle_count = getattr(self, "_sync_cycle_count", 0) + 1
        if self._sync_cycle_count % 4 in (0, 1):
            try:
                db_ws = pace_sheets_api_call(sh.worksheet, "DB")
                db_igns = [r[0].strip() for r in pace_sheets_api_call(db_ws.get_values, "A2:A151") if r and r[0].strip()]
                if db_igns:
                    flushed = database.flush_inactive_auction_bids(db_igns)
                    if flushed > 0:
                        changes_detected = True
                        logger.info(f"Ghost bid flush: Cancelled {flushed} bids for departed members no longer on DB roster.")
            except Exception as e:
                logger.debug(f"Could not check DB tab for ghost bids: {e}")

        # Build collision-safe stale_previous_ign -> current_ign map so Columns P:T auto-canonicalize across renames
        stale_prio_alias_map: Dict[str, str] = {}
        try:
            prof_rows = database.execute_query(
                "SELECT ign, previous_ign FROM member_profiles WHERE ign IS NOT NULL AND TRIM(ign) != ''",
                fetch_all=True,
            )
            if isinstance(prof_rows, list):
                active_current_lower = {
                    str(r.get("ign") or "").strip().lower()
                    for r in prof_rows
                    if isinstance(r, dict) and str(r.get("ign") or "").strip()
                }
                for r in prof_rows:
                    if not isinstance(r, dict):
                        continue
                    curr_ign = str(r.get("ign") or "").strip()
                    prev_ign = str(r.get("previous_ign") or "").strip()
                    if curr_ign and prev_ign and curr_ign.lower() != prev_ign.lower():
                        if prev_ign.lower() not in active_current_lower:
                            stale_prio_alias_map[prev_ign.lower()] = curr_ign
        except Exception:
            stale_prio_alias_map = {}

        # Ingest Category-Scoped Stealth Priority Lists from Columns P (Cards), Q (Relics), R (Gear), S (Chests), T (Materials)
        sheet_prio: Dict[str, List[str]] = {"Card": [], "Relic": [], "Gear": [], "Chest": [], "Material": []}
        prio_cell_heals: List[Dict[str, Any]] = []
        prio_cols = [
            (15, "P", "Card", ("cards", "card", "priority", "ign", "name")),
            (16, "Q", "Relic", ("relics", "relic", "priority", "ign", "name")),
            (17, "R", "Gear", ("gear", "gears", "priority", "ign", "name")),
            (18, "S", "Chest", ("chests", "chest", "priority", "ign", "name")),
            (19, "T", "Material", ("materials", "material", "priority", "ign", "name")),
        ]
        for row_idx_1based, row in enumerate(all_values[1:], start=2):  # skip header row 1
            for col_idx, col_letter, cat_key, ignored_headers in prio_cols:
                if len(row) > col_idx and row[col_idx].strip():
                    raw_val = row[col_idx].strip()
                    if raw_val.lower() in ignored_headers:
                        continue
                    canon_val = stale_prio_alias_map.get(raw_val.lower(), raw_val)
                    if canon_val != raw_val:
                        prio_cell_heals.append({"range": f"{col_letter}{row_idx_1based}", "values": [[canon_val]]})
                    if canon_val not in sheet_prio[cat_key]:
                        sheet_prio[cat_key].append(canon_val)

        if prio_cell_heals:
            try:
                pace_sheets_api_call(ws.batch_update, prio_cell_heals)
                logger.info(f"Healed {len(prio_cell_heals)} stale renamed IGN cell(s) in Guild Auction priority columns P:T.")
            except Exception as heal_err:
                logger.debug(f"Non-fatal error healing priority columns P:T: {heal_err}")

        current_category_priorities = database.get_auction_category_priorities()
        if sheet_prio != current_category_priorities:
            database.set_auction_category_priorities(sheet_prio)
            changes_detected = True
            logger.info(
                f"Stealth category priorities updated from Google Sheet: "
                f"Cards={sheet_prio['Card']}, Relics={sheet_prio['Relic']}, Gear={sheet_prio['Gear']}, "
                f"Chest={sheet_prio['Chest']}, Material={sheet_prio['Material']}"
            )

        # Merge caller's unsynced snapshot with any rows newly dirtied during reverse-sync / rotation / ghost flush
        fresh_unsynced = database.get_unsynced_auction_requests(limit=200) if changes_detected else []
        unsynced_by_id: Dict[str, Dict[str, Any]] = {}
        for u in (unsynced or []):
            if u.get("request_id"):
                unsynced_by_id[u["request_id"]] = u
        for u in (fresh_unsynced or []):
            if isinstance(u, dict) and u.get("request_id"):
                unsynced_by_id[u["request_id"]] = u
        effective_unsynced = list(unsynced_by_id.values())

        # Propagate reverse-synced status updates to Supabase (non-fatal, resilient via outbox)
        for sb_req_id, sb_status in supabase_status_updates:
            try:
                _safe_supabase_auction_action("update_status", sb_req_id, sb_status)
            except Exception as sb_err:
                logger.debug(f"Supabase status propagation skipped for {sb_req_id}: {sb_err}")

        if not effective_unsynced:
            return {
                "changes_detected": changes_detected,
                "awarded_units": awarded_units,
                "quarantined_duplicates": quarantined_duplicates,
            }

        rows_to_append = []
        cell_batch_updates = []
        noop_synced_snapshots: List[Any] = []
        batch_synced_snapshots: List[Any] = []
        append_synced_snapshots: List[Any] = []

        for unit in effective_unsynced:
            req_id = unit["request_id"]
            unit_snapshot: Any = (
                {"request_id": req_id, "updated_at": unit.get("updated_at")}
                if unit.get("updated_at")
                else req_id
            )
            if req_id in existing_sheet_map:
                row_num = existing_sheet_map[req_id]
                sheet_row = all_values[row_num - 1]
                current_sheet_time = sheet_row[0].strip() if len(sheet_row) > 0 else ""
                current_sheet_status = sheet_row[5].strip() if len(sheet_row) > 5 else ""

                # Never overwrite Awarded status in the sheet; ensure Fair-Share rotation runs if local wasn't Awarded yet
                if current_sheet_status == "Awarded":
                    if unit.get("status") != "Awarded":
                        awarded_rec = database.award_auction_unit_direct(
                            req_id,
                            event_source="Google Sheet",
                            sheet_synced=1,
                            allow_on_hold=True,
                        )
                        if awarded_rec:
                            changes_detected = True
                            awarded_units.append(awarded_rec)
                    else:
                        noop_synced_snapshots.append(unit_snapshot)
                    continue

                unit_cell_updates = []

                # Sync Timestamp (Col A) if rotated/passed
                unit_created_utc = database.normalize_utc_timestamp(unit.get("created_at"), fallback="")
                if unit_created_utc and unit_created_utc != current_sheet_time:
                    unit_cell_updates.append({"range": f"A{row_num}", "values": [[unit_created_utc]]})

                # Sync IGN update if changed
                current_sheet_ign = sheet_row[1] if len(sheet_row) > 1 else ""
                if unit.get("ign") and unit["ign"] != current_sheet_ign:
                    unit_cell_updates.append({"range": f"B{row_num}", "values": [[unit["ign"]]]})

                # Sync Category update if changed
                current_sheet_cat = sheet_row[2] if len(sheet_row) > 2 else ""
                if unit.get("category") and unit["category"] != current_sheet_cat:
                    unit_cell_updates.append({"range": f"C{row_num}", "values": [[unit["category"]]]})

                # Sync Item update if changed
                current_sheet_item = sheet_row[3] if len(sheet_row) > 3 else ""
                item_val = sanitize_item_name(unit.get("canonical_item") or unit.get("item") or "")
                if item_val and item_val != current_sheet_item:
                    unit_cell_updates.append({"range": f"D{row_num}", "values": [[item_val]]})

                if unit["status"] != current_sheet_status:
                    # Update status column (Col F is col 6)
                    unit_cell_updates.append({"range": f"F{row_num}", "values": [[unit["status"]]]})

                if unit_cell_updates:
                    cell_batch_updates.extend(unit_cell_updates)
                    batch_synced_snapshots.append(unit_snapshot)
                else:
                    noop_synced_snapshots.append(unit_snapshot)
            else:
                # If this record was cancelled or removed, NEVER append it to the sheet!
                if "Cancelled" in unit.get("status", ""):
                    noop_synced_snapshots.append(unit_snapshot)
                    continue

                # Format safety against sheet injection
                item_val = sanitize_item_name(unit.get("canonical_item") or unit["item"])
                unit_created_utc = database.normalize_utc_timestamp(unit.get("created_at"))

                row_data = [
                    unit_created_utc,
                    unit["ign"],
                    unit["category"],
                    item_val,
                    unit["unit_label"],
                    unit["status"],
                    req_id,
                    unit["message_link"],
                ]
                rows_to_append.append(row_data)
                append_synced_snapshots.append(unit_snapshot)

        verified_synced_snapshots: List[Dict[str, Optional[str]]] = list(noop_synced_snapshots)

        # B10-F04: Only acknowledge batch_synced_snapshots if ws.batch_update succeeds!
        if cell_batch_updates:
            try:
                pace_sheets_api_call(ws.batch_update, cell_batch_updates, value_input_option="USER_ENTERED")
                verified_synced_snapshots.extend(batch_synced_snapshots)
                logger.info(f"Batch updated {len(cell_batch_updates)} cell(s) in Google Sheet '{tab_name}'.")
            except Exception as batch_err:
                logger.error(f"Failed to batch update cells in '{tab_name}': {batch_err}")

        # B10-F04: Only acknowledge append_synced_snapshots if ws.update succeeds!
        if rows_to_append:
            try:
                # Deterministically calculate the next free row in Columns A:H based on existing ledger records
                # to strictly prevent any collision or spill into Columns K:N (Bidding Board).
                max_existing_row = max(existing_sheet_map.values()) if existing_sheet_map else 1
                ledger_rows_count = len([r for r in all_values if len(r) > 0 and r[0].strip()])
                next_row = max(max_existing_row, ledger_rows_count) + 1
                target_range = f"A{next_row}:H{next_row + len(rows_to_append) - 1}"
                pace_sheets_api_call(ws.update, values=rows_to_append, range_name=target_range, value_input_option="RAW")
                verified_synced_snapshots.extend(append_synced_snapshots)
                logger.info(f"Appended {len(rows_to_append)} auction rows to Google Sheet '{tab_name}' at {target_range}.")
            except Exception as append_err:
                logger.error(f"Failed to append auction rows to '{tab_name}': {append_err}")

        if verified_synced_snapshots:
            marked = database.mark_auction_requests_synced(verified_synced_snapshots)
            logger.info(f"Marked {marked} auction records as synced in SQLite.")

        return {
            "changes_detected": changes_detected,
            "awarded_units": awarded_units,
            "quarantined_duplicates": quarantined_duplicates,
        }


async def setup(bot: commands.Bot):
    await bot.add_cog(GuildAuction(bot))
