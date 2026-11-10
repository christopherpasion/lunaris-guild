from unittest.mock import MagicMock, patch

def test_get_gl_leadership_state_mock():
    mock_client = MagicMock()
    mock_response = {
        "sheets": [{
            "data": [
                {
                    "rowData": [
                        {"values": [{"userEnteredValue": {"stringValue": "meowi"}}]},
                        {"values": [{"userEnteredValue": {"stringValue": "Hey"}}]}
                    ]
                }
            ]
        }]
    }
    mock_client.http_client.request.return_value.json.return_value = mock_response

    with patch("services.sheets.get_gspread_client", return_value=mock_client):
        from services.sheets import get_gl_leadership_state
        state = get_gl_leadership_state()
        assert state == ("meowi", "hey")


def test_gl_squad_header_pattern():
    import re
    pat = re.compile(
        r"^(TOP|MID|BOT|FLEX|PZ|ALPHA)\b(\s*(\d+|MVP|TOP|MID|BOT))?(\s*[-:].*)?$|^DNP$|^UNDECIDED$",
        re.IGNORECASE
    )

    valid_headers = [
        "TOP 1", "TOP 2", "TOP 3", "TOP 4",
        "TOP MVP- PORTAL DEF", "TOP MVP - MVP PRIORITY",
        "MID 1", "MID 2", "MID 3", "MID 4",
        "BOT 1", "BOT 2", "BOT 3", "BOT 4",
        "BOT MVP - PORTAL DEF", "BOT MVP - MVP PRIORITY",
        "FLEX 3", "FLEX 4", "FLEX TOP", "FLEX MID", "FLEX BOT",
        "DNP", "UNDECIDED", "PZ 1", "ALPHA"
    ]
    for h in valid_headers:
        assert pat.match(h) is not None, f"Pattern failed to match valid header: {h}"

    member_names = ["Basilio", "Mikatsu", "Oinkie", "TopGun", "Alpharock", "BotHunter"]
    for m in member_names:
        assert pat.match(m) is None, f"Pattern incorrectly matched member: {m}"
    assert pat.match("TopGun") is None, "Pattern must not match TopGun due to word boundary"


def test_sub_leadership_padding_logic():
    # Simulates detection of 17 leaders in Sub (Z8:Z24)
    detected_17 = [f"Z{r}" for r in range(8, 25)]
    assert len(detected_17) == 17

    # Logic under test
    if len(detected_17) >= 17:
        sub_ldr_refs = detected_17 + [f"Z{8 + len(detected_17)}"] * max(0, 18 - len(detected_17))
    else:
        sub_ldr_refs = [f"Z{r}" for r in range(8, 26)]

    assert len(sub_ldr_refs) == 18
    assert sub_ldr_refs[0] == "Z8"
    assert sub_ldr_refs[16] == "Z24"
    assert sub_ldr_refs[17] == "Z25"

