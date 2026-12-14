import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

try:
    import pytest
except ImportError:
    pytest = None

from services.auction_parser import (
    parse_auction_post,
    sanitize_item_name,
    ALLOWED_CATEGORIES,
    AuctionItemRequest
)


def test_standard_single_block():
    text = """
    Category: Card
    Item: Orc Hero Card
    Qty: 2
    """
    res = parse_auction_post(text)
    assert res.is_valid
    assert len(res.items) == 1
    assert res.items[0] == AuctionItemRequest(category="Card", item="Orc Hero Card", qty=2, canonical_item="Mirage: Orc Hero Card")


def test_markdown_bold_and_spacing():
    text = """
    **Category:** Gear
    **Item :** Lv 90 Royal Rogue Treasure
    **Qty:** 1
    """
    res = parse_auction_post(text)
    assert res.is_valid
    assert len(res.items) == 1
    assert res.items[0] == AuctionItemRequest(category="Gear", item="Lv 90 Royal Rogue Treasure", qty=1, canonical_item="Lvl 90 Royal Rogue Treasure")


def test_multi_block_in_single_message():
    text = """
    Category: Card
    Item: Orc Hero Card
    Qty: 2

    Category: Relic
    Item: Royal Cold Heart
    Qty: 1
    """
    res = parse_auction_post(text)
    assert res.is_valid
    assert len(res.items) == 2
    assert res.items[0] == AuctionItemRequest(category="Card", item="Orc Hero Card", qty=2, canonical_item="Mirage: Orc Hero Card")
    assert res.items[1] == AuctionItemRequest(category="Gear", item="Royal Cold Heart", qty=1, canonical_item="Lvl 90 Royal Cold Heart")


def test_ignored_ign_and_team_fields():
    text = """
    IGN: -Diogy-
    Team: Sub
    Category: Gear
    Item: Royal Cold Heart
    Qty: 1
    """
    res = parse_auction_post(text)
    assert res.is_valid
    assert len(res.items) == 1
    assert res.items[0] == AuctionItemRequest(category="Gear", item="Royal Cold Heart", qty=1, canonical_item="Lvl 90 Royal Cold Heart")


def test_canonicalize_item_name():
    from services.auction_parser import canonicalize_item_name
    # Card auto-append & Mirage normalization
    assert canonicalize_item_name("Mistress", "Card") == "Mirage: Mistress Card"
    assert canonicalize_item_name("Orc Hero Card", "Card") == "Mirage: Orc Hero Card"
    assert canonicalize_item_name("Mirage: Orc Hero Card", "Card") == "Mirage: Orc Hero Card"
    assert canonicalize_item_name("Mistress Mirage Card", "Card") == "Mirage: Mistress Card"
    assert canonicalize_item_name("Mirage Mistress Mirage Card", "Card") == "Mirage: Mistress Card"
    assert canonicalize_item_name("Mirage Phreeoni Card", "Card") == "Mirage: Phreeoni Card"
    assert canonicalize_item_name("Phreeoni Mirage Card", "Card") == "Mirage: Phreeoni Card"
    assert canonicalize_item_name("mirage phreoni card", "Card") == "Mirage: Phreeoni Card"

    # Gear level prefixing & Royal default to 90
    assert canonicalize_item_name("Royal Orleans Necklace 90", "Gear") == "Lvl 90 Royal Orleans Necklace"
    assert canonicalize_item_name("Royal Orlean's Necklace lvl 90", "Gear") == "Lvl 90 Royal Orleans Necklace"
    assert canonicalize_item_name("Lvl 90 Royal Orlean’s Necklace", "Gear") == "Lvl 90 Royal Orleans Necklace"
    assert canonicalize_item_name("Orleans Gloves", "Gear") == "Lvl 90 Royal Orleans Gloves"
    assert canonicalize_item_name("Orleans Necklace", "Gear") == "Lvl 90 Royal Orleans Necklace"
    assert canonicalize_item_name("Royal Cold Heart", "Gear") == "Lvl 90 Royal Cold Heart"
    assert canonicalize_item_name("Royal Cold Heart lvl90", "Gear") == "Lvl 90 Royal Cold Heart"
    assert canonicalize_item_name("Royal rogues treasure lvl 90", "Gear") == "Lvl 90 Royal Rogue Treasure"
    assert canonicalize_item_name("Royal Rogue's Treasure III", "Gear") == "Lvl 90 Royal Rogue Treasure"
    assert canonicalize_item_name("Morigain's Belt", "Gear") == "Lvl 90 Royal Morriganes Belt"
    assert canonicalize_item_name("Morrigane Pendant", "Gear") == "Lvl 90 Royal Morriganes Pendant"
    assert canonicalize_item_name("Clamorous Ring", "Gear") == "Lvl 90 Royal Clamorous Ring"

    # Tier merging & Glove normalization
    assert canonicalize_item_name("Lvl 90 Royal Orlean’s Glove III", "Gear") == "Lvl 90 Royal Orleans Gloves"
    assert canonicalize_item_name("Royal Kind Heart III (Level 90)", "Gear") == "Lvl 90 Royal Kind Heart"

    # Royal items auto-corrected to Gear even if passed as Relic
    assert canonicalize_item_name("Royal Bradium Brooch 90", "Relic") == "Lvl 90 Royal Bradium Brooch"
    assert canonicalize_item_name("Royal Nile Rose 90", "Relic") == "Lvl 90 Royal Nile Rose"


    # Relics - Canonical format <Base Relic>: <Tier> with typo correction and punctuation tolerance
    assert canonicalize_item_name("Luminous aegis divine", "Relic") == "Luminous Aegis: Divine"
    assert canonicalize_item_name("Luminous Aegis: Divine", "Relic") == "Luminous Aegis: Divine"
    assert canonicalize_item_name("Luminous Aegis: Sage", "Relic") == "Luminous Aegis: Sage"
    assert canonicalize_item_name("Blade Of Ruin : Devine", "Relic") == "Blade of Ruin: Divine"
    assert canonicalize_item_name("Blade of Ruin - Divine", "Relic") == "Blade of Ruin: Divine"
    assert canonicalize_item_name("Blade of Ruin: Divine", "Relic") == "Blade of Ruin: Divine"
    assert canonicalize_item_name("Eternal Strings - Aurora", "Relic") == "Eternal Strings: Aurora"
    assert canonicalize_item_name("Eternal Strings - Divine", "Relic") == "Eternal Strings: Divine"
    assert canonicalize_item_name("Eternal Strings: Sage", "Relic") == "Eternal Strings: Sage"
    assert canonicalize_item_name("Blade of Decay - Aurora", "Relic") == "Blade of Decay: Aurora"
    assert canonicalize_item_name("Blade of Decat: Sage", "Relic") == "Blade of Decay: Sage"
    assert canonicalize_item_name("intimidation horn sage", "Relic") == "Intimidating Horn: Sage"
    assert canonicalize_item_name("Blade of Oblivion - Omniverse", "Relic") == "Blade of Oblivion: Omniverse"
    assert canonicalize_item_name("Blade Of Oblivion : Omniverse", "Relic") == "Blade of Oblivion: Omniverse"
    assert canonicalize_item_name("harmonic sage", "Relic") == "Harmony Crystal: Sage"
    assert canonicalize_item_name("Harmonic Crystal Sage", "Relic") == "Harmony Crystal: Sage"
    assert canonicalize_item_name("scepter of judgment sage", "Relic") == "Judex Scepter: Sage"
    assert canonicalize_item_name("blessed of laurel sage", "Relic") == "Blessed Laurel: Sage"



def test_qty_variations():
    # 2x, x2
    res1 = parse_auction_post("Category: Card\nItem: Orc Hero Card\nQty: 2x")
    assert res1.is_valid and res1.items[0].qty == 2

    res2 = parse_auction_post("Category: Card\nItem: Orc Hero Card\nQty: x5")
    assert res2.is_valid and res2.items[0].qty == 5

    # Out of bounds
    res_zero = parse_auction_post("Category: Card\nItem: Orc Hero Card\nQty: 0")
    assert not res_zero.is_valid
    assert "out of range" in res_zero.error_message

    res_eleven = parse_auction_post("Category: Card\nItem: Orc Hero Card\nQty: 11")
    assert not res_eleven.is_valid
    assert "out of range" in res_eleven.error_message

    res_neg = parse_auction_post("Category: Card\nItem: Orc Hero Card\nQty: -1")
    assert not res_neg.is_valid

    res_str = parse_auction_post("Category: Card\nItem: Orc Hero Card\nQty: two")
    assert not res_str.is_valid
    assert "Invalid quantity" in res_str.error_message


def test_category_validation():
    # Plural and casing
    for cat in ["gear", "gears", "Card", "Cards", "RELIC", "relics"]:
        if "relic" in cat.lower():
            item_val = "Luminous Aegis: Divine"
        elif "gear" in cat.lower():
            item_val = "Royal Cold Heart"
        else:
            item_val = "Orc Hero Card"
        res = parse_auction_post(f"Category: {cat}\nItem: {item_val}\nQty: 1")
        assert res.is_valid
        assert res.items[0].category in ("Gear", "Card", "Relic")

    # Invalid category (e.g. Consumable)
    res_bad_cat = parse_auction_post("Category: Consumable\nItem: Blue Potion\nQty: 4")
    assert not res_bad_cat.is_valid
    assert "Invalid category 'Consumable'" in res_bad_cat.error_message

    # Invalid Material item (non-Ymir Crystal)
    res_mat = parse_auction_post("Category: Material\nItem: Blue Page\nQty: 4")
    assert not res_mat.is_valid
    assert "Invalid Material item 'Blue Page'" in res_mat.error_message


def test_formula_injection_and_mentions():
    # Formula injection protection directly and via post
    assert sanitize_item_name("=SUM(A1:B10)").startswith("'=")

    text = """
    Category: Gear
    Item: =SUM(A1:B10) Royal Cold Heart
    Qty: 1
    """
    res = parse_auction_post(text)
    assert res.is_valid
    assert res.items[0].item.startswith("'=")

    # Mention stripping
    text_mention = """
    Category: Card
    Item: <@123456789> @everyone Orc Hero Card
    Qty: 1
    """
    res_m = parse_auction_post(text_mention)
    assert res_m.is_valid
    assert res_m.items[0].item == "Orc Hero Card"


def test_missing_fields_incomplete_block():
    text = """
    Category: Card
    Item: Orc Hero Card
    """
    res = parse_auction_post(text)
    assert not res.is_valid
    assert "Missing: Qty" in res.error_message


def test_unstructured_past_messages_rejected():
    # Past style posts without colons or key labels
    text = "Lv 90 Royal Rogue Treasure / Royal Cold Heart"
    res = parse_auction_post(text)
    assert not res.is_valid
    assert "missing a colon" in res.error_message


def test_item_name_with_colon():
    text = """
    Category: Card
    Item: Card: Orc Hero Card
    Qty: 1
    """
    res = parse_auction_post(text)
    assert res.is_valid
    assert res.items[0].item == "Card: Orc Hero Card"
    assert res.items[0].canonical_item == "Mirage: Orc Hero Card"


def test_unicode_item_name():
    text = """
    Category: Gear
    Item: 薩綺Sacchi's Royal Cold Heart ⚔️
    Qty: 1
    """
    res = parse_auction_post(text)
    assert res.is_valid
    assert "薩綺Sacchi's" in res.items[0].item
    assert res.items[0].canonical_item == "Lvl 90 Royal Cold Heart"


def test_royal_is_gear_and_card_is_card():
    # Royal item misclassified as Relic by user -> auto-corrected to Gear!
    text_royal = """
    Category: Relic
    Item: Royal Nile Rose 90
    Qty: 1
    """
    res1 = parse_auction_post(text_royal)
    assert res1.is_valid
    assert res1.items[0].category == "Gear"

    # Card item with omitted category -> auto-classified to Card!
    text_card = """
    Item: Orc Hero Card
    Qty: 1
    """
    res2 = parse_auction_post(text_card)
    assert res2.is_valid
    assert res2.items[0].category == "Card"

    # Non-royal non-card item with Relic category -> remains Relic
    text_relic = """
    Category: Relic
    Item: Luminous aegis divine
    Qty: 1
    """
    res3 = parse_auction_post(text_relic)
    assert res3.is_valid
    assert res3.items[0].category == "Relic"

    # Mirage item with omitted or misclassified category -> auto-classified to Card!
    text_mirage = """
    Category: Relic
    Item: Mirage Phreeoni
    Qty: 1
    """
    res4 = parse_auction_post(text_mirage)
    assert res4.is_valid
    assert res4.items[0].category == "Card"
    assert res4.items[0].canonical_item == "Mirage: Phreeoni Card"


def test_empty_content():
    assert not parse_auction_post("").is_valid
    assert not parse_auction_post("   \n  ").is_valid


def test_relic_mandatory_tier():
    # Untiered Relic -> Rejection
    text_invalid = """
    Category: Relic
    Item: Luminous Aegis
    Qty: 1
    """
    res_inv = parse_auction_post(text_invalid)
    assert not res_inv.is_valid
    assert "missing a recognized tier" in res_inv.error_message
    assert "e.g. 'Luminous Aegis: Divine'" in res_inv.error_message

    # Invalid pseudo-tier -> Rejection with clean example (no nested colon)
    text_inv_pseudo = """
    Category: Relic
    Item: Eternal Strings: FooBar
    Qty: 1
    """
    res_inv_pseudo = parse_auction_post(text_inv_pseudo)
    assert not res_inv_pseudo.is_valid
    assert "e.g. 'Eternal Strings: Divine'" in res_inv_pseudo.error_message
    assert "FooBar: Divine" not in res_inv_pseudo.error_message

    # Tiered Relic: Divine -> Success
    text_divine = """
    Category: Relic
    Item: Luminous Aegis: Divine
    Qty: 1
    """
    res_divine = parse_auction_post(text_divine)
    assert res_divine.is_valid
    assert res_divine.items[0].canonical_item == "Luminous Aegis: Divine"

    # Tiered Relic: Destiny -> Success
    text_destiny = """
    Category: Relic
    Item: Eternal Strings: Destiny
    Qty: 1
    """
    res_destiny = parse_auction_post(text_destiny)
    assert res_destiny.is_valid
    assert res_destiny.items[0].canonical_item == "Eternal Strings: Destiny"

    # Two-Word Tiered Relic: Ice Coffin, Sword Tomb, Shadow Shackle -> Success
    text_multi = """
    Category: Relic
    Item: Blade of Ruin: Ice Coffin
    Qty: 1
    Category: Relic
    Item: Blade of Oblivion: Sword Tomb
    Qty: 1
    Category: Relic
    Item: Intimidating Horn: Shadow Shackle
    Qty: 1
    """
    res_multi = parse_auction_post(text_multi)
    assert res_multi.is_valid
    assert len(res_multi.items) == 3
    assert res_multi.items[0].canonical_item == "Blade of Ruin: Ice Coffin"
    assert res_multi.items[1].canonical_item == "Blade of Oblivion: Sword Tomb"
    assert res_multi.items[2].canonical_item == "Intimidating Horn: Shadow Shackle"

    # Separated Single-Word Tiers: Judex, Dictum, Chrono, Axis, Eternal, Gloom -> Success
    text_single_words = """
    Category: Relic
    Item: Judex Scepter: Destiny
    Qty: 1
    Category: Relic
    Item: Relic Item: Chrono
    Qty: 1
    Category: Relic
    Item: Relic Item: Axis
    Qty: 1
    Category: Relic
    Item: Relic Item: Gloom
    Qty: 1
    """
    res_single = parse_auction_post(text_single_words)
    assert res_single.is_valid
    assert res_single.items[0].canonical_item == "Judex Scepter: Destiny"
    assert res_single.items[1].canonical_item == "Relic Item: Chrono"
    assert res_single.items[2].canonical_item == "Relic Item: Axis"
    assert res_single.items[3].canonical_item == "Relic Item: Gloom"


def test_morrigane_set_decomposition():
    # 1. Qty: 1 decomposes into 1 Belt and 1 Pendant
    text1 = """
    Category: Gear
    Item: Morrigane set
    Qty: 1
    """
    res1 = parse_auction_post(text1)
    assert res1.is_valid
    assert len(res1.items) == 2
    assert res1.items[0] == AuctionItemRequest(
        category="Gear", item="Morriganes Belt", qty=1, canonical_item="Lvl 90 Royal Morriganes Belt"
    )
    assert res1.items[1] == AuctionItemRequest(
        category="Gear", item="Morriganes Pendant", qty=1, canonical_item="Lvl 90 Royal Morriganes Pendant"
    )

    # 2. Qty: 2 (like Moloch's post) decomposes into 1 Belt and 1 Pendant
    text2 = """
    Category: gears
    Item: Morrigane set
    QTY: 2
    """
    res2 = parse_auction_post(text2)
    assert res2.is_valid
    assert len(res2.items) == 2
    assert res2.items[0] == AuctionItemRequest(
        category="Gear", item="Morriganes Belt", qty=1, canonical_item="Lvl 90 Royal Morriganes Belt"
    )
    assert res2.items[1] == AuctionItemRequest(
        category="Gear", item="Morriganes Pendant", qty=1, canonical_item="Lvl 90 Royal Morriganes Pendant"
    )

    # 3. Qty: 3 decomposes into 3 Belts and 3 Pendants (B06-F15 monotonic expansion)
    text3 = """
    Category: Gear
    Item: Morrigane set
    Qty: 3
    """
    res3 = parse_auction_post(text3)
    assert res3.is_valid
    assert len(res3.items) == 2
    assert res3.items[0].qty == 3
    assert res3.items[1].qty == 3

    # 4. Qty: 4 decomposes into 4 Belts and 4 Pendants (B06-F15 monotonic expansion)
    text4 = """
    Category: Gear
    Item: Morrigane set
    Qty: 4
    """
    res4 = parse_auction_post(text4)
    assert res4.is_valid
    assert len(res4.items) == 2
    assert res4.items[0].qty == 4
    assert res4.items[1].qty == 4


def test_all_14_gear_accessories_and_tiers():
    from services.auction_parser import canonicalize_item_name

    # 1. Eye of Dullahan
    assert canonicalize_item_name("Royal Eye of Dullahan II", "Gear") == "Lvl 80 Royal Eye of Dullahan"
    assert canonicalize_item_name("Eye of Dullahan", "Gear") == "Lvl 90 Royal Eye of Dullahan"
    assert canonicalize_item_name("Dullahan Ring IV", "Gear") == "Lvl 100 Royal Eye of Dullahan"
    assert canonicalize_item_name("Lvl 70 Royal Eye of Dullahan", "Gear") == "Lvl 70 Royal Eye of Dullahan"

    # 2. Safety Ring
    assert canonicalize_item_name("Royal Safety Ring II", "Gear") == "Lvl 80 Royal Safety Ring"
    assert canonicalize_item_name("Safety Ring", "Gear") == "Lvl 90 Royal Safety Ring"
    assert canonicalize_item_name("Safety Ring III", "Gear") == "Lvl 90 Royal Safety Ring"

    # 3. Flower Ring
    assert canonicalize_item_name("Royal Flower Ring II", "Gear") == "Lvl 80 Royal Flower Ring"
    assert canonicalize_item_name("Flower Ring", "Gear") == "Lvl 90 Royal Flower Ring"

    # 4. Kind Heart
    assert canonicalize_item_name("Royal Kind Heart II", "Gear") == "Lvl 80 Royal Kind Heart"
    assert canonicalize_item_name("Royal Kind Heart III (Level 90)", "Gear") == "Lvl 90 Royal Kind Heart"
    assert canonicalize_item_name("Kind Heart", "Gear") == "Lvl 90 Royal Kind Heart"

    # 5. Nile Rose
    assert canonicalize_item_name("Royal Nile Rose II", "Gear") == "Lvl 80 Royal Nile Rose"
    assert canonicalize_item_name("Nile Rose 90", "Gear") == "Lvl 90 Royal Nile Rose"

    # 6. Bradium Brooch
    assert canonicalize_item_name("Royal Bradium Brooch II", "Gear") == "Lvl 80 Royal Bradium Brooch"
    assert canonicalize_item_name("Bradium Brooch", "Gear") == "Lvl 90 Royal Bradium Brooch"

    # 7. Golden Bell
    assert canonicalize_item_name("Royal Golden Bell II", "Gear") == "Lvl 80 Royal Golden Bell"
    assert canonicalize_item_name("Golden Bell", "Gear") == "Lvl 90 Royal Golden Bell"
    assert canonicalize_item_name("Gold Bell IV", "Gear") == "Lvl 100 Royal Golden Bell"

    # 8. Clamorous Ring
    assert canonicalize_item_name("Royal Clamorous Ring II", "Gear") == "Lvl 80 Royal Clamorous Ring"
    assert canonicalize_item_name("Clamorous Ring", "Gear") == "Lvl 90 Royal Clamorous Ring"

    # 9. Morriganes Belt
    assert canonicalize_item_name("Royal Morrigane's Belt II", "Gear") == "Lvl 80 Royal Morriganes Belt"
    assert canonicalize_item_name("Morriganes Belt", "Gear") == "Lvl 90 Royal Morriganes Belt"
    assert canonicalize_item_name("Morigain Belt I", "Gear") == "Lvl 70 Royal Morriganes Belt"

    # 10. Morriganes Pendant
    assert canonicalize_item_name("Royal Morrigane's Pendant II", "Gear") == "Lvl 80 Royal Morriganes Pendant"
    assert canonicalize_item_name("Morriganes Pendant", "Gear") == "Lvl 90 Royal Morriganes Pendant"

    # 11. Cold Heart
    assert canonicalize_item_name("Royal Cold Heart II", "Gear") == "Lvl 80 Royal Cold Heart"
    assert canonicalize_item_name("Cold Heart", "Gear") == "Lvl 90 Royal Cold Heart"
    assert canonicalize_item_name("Royal Cold Heart III", "Gear") == "Lvl 90 Royal Cold Heart"

    # 12. Rogue Treasure
    assert canonicalize_item_name("Royal Rogue's Treasure II", "Gear") == "Lvl 80 Royal Rogue Treasure"
    assert canonicalize_item_name("Rogues Treasure", "Gear") == "Lvl 90 Royal Rogue Treasure"
    assert canonicalize_item_name("Royal Rogue Treasure III", "Gear") == "Lvl 90 Royal Rogue Treasure"

    # 13. Orleans Necklace
    assert canonicalize_item_name("Royal Orleans's Necklace II", "Gear") == "Lvl 80 Royal Orleans Necklace"
    assert canonicalize_item_name("Orleans Necklace", "Gear") == "Lvl 90 Royal Orleans Necklace"
    assert canonicalize_item_name("Orlean's Necklace lvl 90", "Gear") == "Lvl 90 Royal Orleans Necklace"

    # 14. Orleans Gloves
    assert canonicalize_item_name("Royal Orleans's Glove II", "Gear") == "Lvl 80 Royal Orleans Gloves"
    assert canonicalize_item_name("Orleans Gloves", "Gear") == "Lvl 90 Royal Orleans Gloves"
    assert canonicalize_item_name("Lvl 90 Royal Orlean’s Glove III", "Gear") == "Lvl 90 Royal Orleans Gloves"


def test_all_8_mirage_cards():
    from services.auction_parser import canonicalize_item_name

    assert canonicalize_item_name("Orc Hero", "Card") == "Mirage: Orc Hero Card"
    assert canonicalize_item_name("Mirage: Orc Hero Card", "Card") == "Mirage: Orc Hero Card"

    assert canonicalize_item_name("Orc Lord", "Card") == "Mirage: Orc Lord Card"
    assert canonicalize_item_name("Mirage Orc Lord Card", "Card") == "Mirage: Orc Lord Card"

    assert canonicalize_item_name("Dracula", "Card") == "Mirage: Dracula Card"
    assert canonicalize_item_name("Mirage Dracula Card", "Card") == "Mirage: Dracula Card"

    assert canonicalize_item_name("Goblin Leader", "Card") == "Mirage: Goblin Leader Card"
    assert canonicalize_item_name("GL Card", "Card") == "Mirage: Goblin Leader Card"

    assert canonicalize_item_name("Osiris", "Card") == "Mirage: Osiris Card"
    assert canonicalize_item_name("Mirage Osiris Card", "Card") == "Mirage: Osiris Card"

    assert canonicalize_item_name("Phreeoni", "Card") == "Mirage: Phreeoni Card"
    assert canonicalize_item_name("mirage phreoni card", "Card") == "Mirage: Phreeoni Card"

    assert canonicalize_item_name("Mistress", "Card") == "Mirage: Mistress Card"
    assert canonicalize_item_name("Mirage Mistress Card", "Card") == "Mirage: Mistress Card"

    assert canonicalize_item_name("Angeling", "Card") == "Mirage: Angeling Card"
    assert canonicalize_item_name("Mirage Angeling Card", "Card") == "Mirage: Angeling Card"


def test_compound_gear_splitting():
    text = """
    Category: Gear
    Item: Royal Rogue's Treasure and Royal Cold Heart
    Qty: 1
    """
    res = parse_auction_post(text)
    assert res.is_valid
    assert len(res.items) == 2
    assert res.items[0] == AuctionItemRequest(
        category="Gear", item="Royal Rogue's Treasure", qty=1, canonical_item="Lvl 90 Royal Rogue Treasure"
    )
    assert res.items[1] == AuctionItemRequest(
        category="Gear", item="Royal Cold Heart", qty=1, canonical_item="Lvl 90 Royal Cold Heart"
    )


def test_compound_cards_splitting():
    text = """
    Category: Card
    Item: Orc Hero Card & Dracula Card
    Qty: 2
    """
    res = parse_auction_post(text)
    assert res.is_valid
    assert len(res.items) == 2
    assert res.items[0] == AuctionItemRequest(
        category="Card", item="Orc Hero Card", qty=2, canonical_item="Mirage: Orc Hero Card"
    )
    assert res.items[1] == AuctionItemRequest(
        category="Card", item="Dracula Card", qty=2, canonical_item="Mirage: Dracula Card"
    )


def test_morrigane_set_tier_support():
    text = """
    Category: Gear
    Item: Morrigane Set II
    Qty: 1
    """
    res = parse_auction_post(text)
    assert res.is_valid
    assert len(res.items) == 2
    assert res.items[0].canonical_item == "Lvl 80 Royal Morriganes Belt"
    assert res.items[1].canonical_item == "Lvl 80 Royal Morriganes Pendant"


def test_void_tag_cleaning():
    text1 = """
    Category: Gear
    Item: Royal Cold Heart lvl90(VOID)
    Qty: 1
    """
    res1 = parse_auction_post(text1)
    assert res1.is_valid
    assert res1.items[0].canonical_item == "Lvl 90 Royal Cold Heart"

    text2 = """
    Category: Gear
    Item: Royal Rogue Treasure lvl90(VOID)
    Qty: 1
    """
    res2 = parse_auction_post(text2)
    assert res2.is_valid
    assert res2.items[0].canonical_item == "Lvl 90 Royal Rogue Treasure"


def test_strict_whitelist_rejections():
    # Non-whitelisted Gear
    text_gear = """
    Category: Gear
    Item: Valkyrie Shield
    Qty: 1
    """
    res_g = parse_auction_post(text_gear)
    assert not res_g.is_valid
    assert "Invalid Gear item 'Valkyrie Shield'" in res_g.error_message
    assert "Guild Auction only allows official tier gear items" in res_g.error_message

    # Non-whitelisted Card
    text_card = """
    Category: Card
    Item: Golden Thief Bug Card
    Qty: 1
    """
    res_c = parse_auction_post(text_card)
    assert not res_c.is_valid
    assert "Invalid Card 'Golden Thief Bug Card'" in res_c.error_message
    assert "Guild Auction only drops the 8 official Mirage cards" in res_c.error_message


def test_khyel_exact_phreooni_case():
    text = """
    Category: Card
    Item: Mirage: Phreooni Card
    Qty: 2

    Category: Card
    Item: Mirage: Dracula Card
    Qty: 2
    """
    res = parse_auction_post(text)
    assert res.is_valid
    assert len(res.items) == 2
    assert res.items[0] == AuctionItemRequest(
        category="Card", item="Mirage: Phreooni Card", qty=2, canonical_item="Mirage: Phreeoni Card"
    )
    assert res.items[1] == AuctionItemRequest(
        category="Card", item="Mirage: Dracula Card", qty=2, canonical_item="Mirage: Dracula Card"
    )


def test_guarded_fuzzy_and_typos():
    from services.auction_parser import canonicalize_item_name

    # Cards
    assert canonicalize_item_name("Phreooni", "Card") == "Mirage: Phreeoni Card"
    assert canonicalize_item_name("draculla", "Card") == "Mirage: Dracula Card"
    assert canonicalize_item_name("ossiris", "Card") == "Mirage: Osiris Card"
    assert canonicalize_item_name("angling card", "Card") == "Mirage: Angeling Card"
    assert canonicalize_item_name("misstress", "Card") == "Mirage: Mistress Card"

    # Gear
    assert canonicalize_item_name("safty ring", "Gear") == "Lvl 90 Royal Safety Ring"
    assert canonicalize_item_name("orleasn gloves", "Gear") == "Lvl 90 Royal Orleans Gloves"
    assert canonicalize_item_name("braidum brooch", "Gear") == "Lvl 90 Royal Bradium Brooch"
    assert canonicalize_item_name("dullhan", "Gear") == "Lvl 90 Royal Eye of Dullahan"
    assert canonicalize_item_name("morrigene belt", "Gear") == "Lvl 90 Royal Morriganes Belt"


def test_collision_and_disambiguation_guards():
    # Ambiguous Orc without Hero or Lord
    text_orc = """
    Category: Card
    Item: Mirage Orc
    Qty: 1
    """
    res_orc = parse_auction_post(text_orc)
    assert not res_orc.is_valid
    assert "Did you mean 'Mirage: Orc" in res_orc.error_message

    # Orleans without slot
    text_orleans = """
    Category: Gear
    Item: Royal Orleans
    Qty: 1
    """
    res_orleans = parse_auction_post(text_orleans)
    assert not res_orleans.is_valid
    assert "Did you mean 'Lvl 90 Royal Orleans" in res_orleans.error_message


def test_did_you_mean_suggestion_in_rejection():
    text = """
    Category: Card
    Item: Mirage Phrooni Card
    Qty: 1
    """
    res = parse_auction_post(text)
    # Even if Phrooni is recognized or rejected, it resolves or suggests Phreeoni
    assert (len(res.items) > 0 and res.items[0].canonical_item == "Mirage: Phreeoni Card") or "Did you mean 'Mirage: Phreeoni Card'?" in (res.error_message or "")


def test_chest_category_flat_and_aliases():
    from services.auction_parser import canonicalize_item_name, normalize_item_category

    # Chest is a first-class category (singular + plural)
    assert ALLOWED_CATEGORIES.get("chest") == "Chest"
    assert ALLOWED_CATEGORIES.get("chests") == "Chest"
    assert normalize_item_category("chests", "irrelevant") == "Chest"
    assert normalize_item_category(None, "Ymir's Radiant Orange Chest") == "Chest"

    res = parse_auction_post("Category: Chest\nItem: Ymir's Radiant Orange Chest\nQty: 1")
    assert res.is_valid
    assert res.items[0] == AuctionItemRequest(
        category="Chest",
        item="Ymir's Radiant Orange Chest",
        qty=1,
        canonical_item="Ymir's Radiant Orange Chest",
    )

    # Tierless aliases collapse to the single canonical Chest name.
    assert canonicalize_item_name("radiant orange chest", "Chest") == "Ymir's Radiant Orange Chest"
    assert canonicalize_item_name("Ymir's Orange Chest", "Chest") == "Ymir's Radiant Orange Chest"
    assert canonicalize_item_name("Ymir’s Radiant Chest", "Chest") == "Ymir's Radiant Orange Chest"


def test_chest_tier_is_stripped_and_category_autodetected():
    # A trailing tier (legacy bulk-post style) is stripped; category is auto-detected from the name.
    for text in (
        "Category: Chest\nItem: Ymir's Radiant Orange Chest: Omniverse\nQty: 4",
        "Category: Relic\nItem: Ymir's Radiant Orange Chest: Omniverse\nQty: 4",
        "Category: Relic\nItem: Ymir’s Radiant Orange Chest:Omniverse\nQty: 4",
        "Item: Ymir's Radiant Orange Chest\nQty: 1",
    ):
        res = parse_auction_post(text)
        assert res.is_valid, text
        assert res.items[0].category == "Chest"
        assert res.items[0].canonical_item == "Ymir's Radiant Orange Chest"


def test_ymir_relic_phy_and_magic_tiers():
    from services.auction_parser import canonicalize_item_name

    # All four Ymir bases accept exactly PHY and Magic (case-insensitive).
    for base in ("Ymir's Crown", "Ymir's Wings", "Ymir's Emblem", "Ymir's Pendant"):
        for tier in ("PHY", "Magic"):
            assert canonicalize_item_name(f"{base}: {tier}", "Relic") == f"{base}: {tier}"
        res = parse_auction_post(f"Category: Relic\nItem: {base}: phy\nQty: 1")
        assert res.is_valid
        assert res.items[0].canonical_item == f"{base}: PHY"

    # Singular "Wing" normalizes to the canonical plural base name.
    assert canonicalize_item_name("Ymir's Wing: Magic", "Relic") == "Ymir's Wings: Magic"
    assert canonicalize_item_name("Ymir Wing - PHY", "Relic") == "Ymir's Wings: PHY"


def test_ymir_tier_and_base_restrictions():
    # Standard tiers are rejected for Ymir bases.
    res_sage = parse_auction_post("Category: Relic\nItem: Ymir's Crown: Sage\nQty: 1")
    assert not res_sage.is_valid
    assert "must use a PHY or Magic tier" in res_sage.error_message

    res_omni = parse_auction_post("Category: Relic\nItem: Ymir's Emblem: Omniverse\nQty: 1")
    assert not res_omni.is_valid
    assert "must use a PHY or Magic tier" in res_omni.error_message

    # PHY / Magic are reserved exclusively for Ymir bases.
    res_non = parse_auction_post("Category: Relic\nItem: Luminous Aegis: PHY\nQty: 1")
    assert not res_non.is_valid
    assert "reserved for Ymir relics" in res_non.error_message

    res_non2 = parse_auction_post("Category: Relic\nItem: Blade of Ruin: Magic\nQty: 1")
    assert not res_non2.is_valid
    assert "reserved for Ymir relics" in res_non2.error_message


def test_ymir_double_tier_is_rejected():
    # Regression: a PHY / Magic token glued into the base followed by a bogus trailing tier
    # was previously accepted (the base no longer matched the Ymir alias map, bypassing the rule).
    for text in (
        "Category: Relic\nItem: Ymir's Crown PHY: Sage\nQty: 1",
        "Category: Relic\nItem: Ymir's Wings PHY - Divine\nQty: 1",
        "Category: Relic\nItem: Ymir's Pendant: Magic: Omniverse\nQty: 1",
    ):
        res = parse_auction_post(text)
        assert not res.is_valid, text
        assert "specifies two tiers" in res.error_message, text


def test_amethyst_chest_flat_aliases_and_autodetect():
    from services.auction_parser import canonicalize_item_name, normalize_item_category

    assert normalize_item_category(None, "Ymir's Amethyst Chest") == "Chest"
    assert canonicalize_item_name("amethyst chest", "Chest") == "Ymir's Amethyst Chest"
    assert canonicalize_item_name("ymir amethyst chest", "Chest") == "Ymir's Amethyst Chest"
    assert canonicalize_item_name("Ymir’s Amethyst Chest", "Chest") == "Ymir's Amethyst Chest"

    for text in (
        "Category: Chest\nItem: Ymir's Amethyst Chest\nQty: 1",
        "Category: Chest\nItem: Ymir's Amethyst Chest: Omniverse\nQty: 2",
        "Category: Relic\nItem: Ymir's Amethyst Chest: Omniverse\nQty: 2",
        "Item: Ymir’s Amethyst Chest\nQty: 1",
    ):
        res = parse_auction_post(text)
        assert res.is_valid, text
        assert res.items[0].category == "Chest"
        assert res.items[0].item == "Ymir's Amethyst Chest"
        assert res.items[0].canonical_item == "Ymir's Amethyst Chest"

    # Ambiguous chest name must be rejected rather than defaulting to Radiant Orange Chest.
    res_ambig = parse_auction_post("Category: Chest\nItem: Ymir's Chest\nQty: 1")
    assert not res_ambig.is_valid
    assert "Ymir's Radiant Orange Chest" in res_ambig.error_message
    assert "Ymir's Amethyst Chest" in res_ambig.error_message


def test_material_category_ymir_crystal_and_no_harmony_collision():
    from services.auction_parser import canonicalize_item_name, normalize_item_category

    # Material is a first-class category (singular + plural)
    assert ALLOWED_CATEGORIES.get("material") == "Material"
    assert ALLOWED_CATEGORIES.get("materials") == "Material"
    assert normalize_item_category("materials", "irrelevant") == "Material"
    assert normalize_item_category(None, "Ymir Crystal") == "Material"
    assert canonicalize_item_name("ymir's crystal", "Material") == "Ymir Crystal"
    assert canonicalize_item_name("Ymir’s Crystal", "Material") == "Ymir Crystal"

    for text in (
        "Category: Material\nItem: Ymir Crystal\nQty: 3",
        "Category: Materials\nItem: Ymir Crystal: Omniverse\nQty: 2",
        "Category: Relic\nItem: Ymir's Crystal\nQty: 1",
        "Item: Ymir Crystal\nQty: 1",
    ):
        res = parse_auction_post(text)
        assert res.is_valid, text
        assert res.items[0].category == "Material"
        assert res.items[0].item == "Ymir Crystal"
        assert res.items[0].canonical_item == "Ymir Crystal"

    # Unknown material items must be rejected strictly.
    res_bad = parse_auction_post("Category: Material\nItem: Random Ore\nQty: 1")
    assert not res_bad.is_valid
    assert "Ymir Crystal" in res_bad.error_message

    # Regression: Relic 'Harmony Crystal: Sage' must NEVER collide with Material 'Ymir Crystal'.
    assert normalize_item_category("Relic", "Harmony Crystal: Sage") == "Relic"
    res_harmony = parse_auction_post("Category: Relic\nItem: Harmony Crystal: Sage\nQty: 1")
    assert res_harmony.is_valid
    assert res_harmony.items[0].category == "Relic"
    assert res_harmony.items[0].canonical_item == "Harmony Crystal: Sage"


def test_discord_auction_views_respect_5_button_row_limit():
    import asyncio
    from unittest.mock import patch
    from cogs.guild_auction import AuctionEphemeralPanelView, LiveAuctionControlView

    async def _check():
        # 1. Ephemeral panel with paginated My Bids (exercises rows 0..3)
        panel = AuctionEphemeralPanelView(user_id=12345, cog=None, active_tab="Material")
        dummy_bids = [
            {"display_item": f"Item {i}", "qty": 1, "message_id": 1000 + i, "created_at": "2026-12-14", "_queue_pos": 1, "_queue_total": 1}
            for i in range(30)
        ]
        panel.attach_my_bids_controls(dummy_bids)
        row_counts = {}
        for child in panel.children:
            assert 0 <= child.row <= 4, f"Invalid row {child.row}"
            row_counts[child.row] = row_counts.get(child.row, 0) + 1
        assert all(cnt <= 5 for cnt in row_counts.values()), f"Row overflow in panel: {row_counts}"

        # 2. LiveAuctionControlView with paginated items (exercises rows 0..4)
        dummy_items = [
            {"item": f"Drop {i}", "category": "Material", "total_units": 1, "bidder_count": 1}
            for i in range(30)
        ]
        with patch("cogs.guild_auction.database.get_active_auction_items_dropdown", return_value=dummy_items), \
             patch("cogs.guild_auction.database.get_item_bidders_live_queue", return_value=[{"ign": "Tester"}]):
            live_view = LiveAuctionControlView(event_name="Test Event", cog=None, selected_category="Material")
        live_rows = {}
        for child in live_view.children:
            assert 0 <= child.row <= 4, f"Invalid row {child.row}"
            live_rows[child.row] = live_rows.get(child.row, 0) + 1
        assert all(cnt <= 5 for cnt in live_rows.values()), f"Row overflow in live_view: {live_rows}"

    asyncio.run(_check())


def test_pass_auction_rotates_all_pending_units_and_cancel_cancels_all():
    import database
    database.init_auction_tables()

    item = "Ymir's Radiant Orange Chest"
    units = [
        {
            "request_id": "pass-test-1-1",
            "message_id": 99001,
            "user_id": 111,
            "ign": "AlphaBidder",
            "team": "",
            "category": "Chest",
            "item": item,
            "canonical_item": item,
            "unit_label": "1/2",
            "qty_total": 2,
            "status": "Pending",
            "message_link": "",
            "created_at": "2026-12-01 10:00:00",
            "updated_at": "2026-12-01 10:00:00",
            "sheet_synced": 1,
        },
        {
            "request_id": "pass-test-1-2",
            "message_id": 99001,
            "user_id": 111,
            "ign": "AlphaBidder",
            "team": "",
            "category": "Chest",
            "item": item,
            "canonical_item": item,
            "unit_label": "2/2",
            "qty_total": 2,
            "status": "Pending",
            "message_link": "",
            "created_at": "2026-12-01 10:00:01",
            "updated_at": "2026-12-01 10:00:01",
            "sheet_synced": 1,
        },
        {
            "request_id": "pass-test-2-1",
            "message_id": 99002,
            "user_id": 222,
            "ign": "BetaBidder",
            "team": "",
            "category": "Chest",
            "item": item,
            "canonical_item": item,
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "",
            "created_at": "2026-12-02 10:00:00",
            "updated_at": "2026-12-02 10:00:00",
            "sheet_synced": 1,
        },
    ]
    database.save_auction_request_units(units)

    # Pass AlphaBidder -> ALL 2 pending units must rotate behind BetaBidder without awarding any unit.
    passed = database.pass_auction_unit_direct("pass-test-1-1")
    assert passed is not None
    assert len(passed["rotated_units"]) == 2
    assert all(u["status"] == "Pending" for u in passed["rotated_units"])
    assert all(u["created_at"] > "2026-12-02 10:00:00" for u in passed["rotated_units"])

    # Officer Cancel BetaBidder -> marks Pending unit Cancelled
    cancelled = database.cancel_auction_bid_direct("pass-test-2-1")
    assert len(cancelled) == 1
    assert cancelled[0]["status"] == "Cancelled"


if __name__ == "__main__":
    import tests.conftest  # Neutralize live DB in standalone mode (B22-F01)
    tests = [obj for name, obj in list(globals().items()) if name.startswith("test_") and callable(obj)]
    print(f"Running {len(tests)} tests...")
    for t in tests:
        t()
        print(f"PASS: {t.__name__}")
    print(f"All {len(tests)} tests passed successfully!")

