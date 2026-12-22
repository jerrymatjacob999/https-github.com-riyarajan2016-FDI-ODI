import pytest

from app.extractor import extract, find_amounts, is_candidate, make_summary, parse_amount


@pytest.mark.parametrize(
    "text, usd_m, inr_cr",
    [
        ("$25 Mn", 25.0, 212.5),
        ("USD 1.2 billion", 1200.0, 10200.0),
        ("Rs 200 Cr", 23.529, 200.0),
        ("₹1,500 crore", 176.471, 1500.0),
        ("INR 50 lakh", 0.059, 0.5),
        ("US$ 3.5M", 3.5, 29.75),
        ("500 crore rupees", 5.882 * 10, 500.0),
    ],
)
def test_parse_amount(text, usd_m, inr_cr):
    amount = parse_amount(text, rate=85.0)
    assert amount is not None
    assert amount.usd_m == pytest.approx(usd_m, rel=1e-3)
    assert amount.inr_cr == pytest.approx(inr_cr, rel=1e-3)


def test_amount_ignores_tiny_unitless_numbers():
    assert find_amounts("Shares rose $2 today", rate=85.0) == []


def names(extraction, origin):
    return {e["name"] for e in extraction.entities if e["origin"] == origin}


def test_foreign_led_funding_is_fdi():
    e = extract("Fintech startup Acme Pay raises $25 Mn in Series B led by Tiger Global, Peak XV")
    assert e.relevant and e.direction == "FDI" and e.deal_type == "funding"
    assert names(e, "India") == {"Acme Pay", "Peak XV"}
    assert names(e, "Foreign") == {"Tiger Global"}
    assert e.amount_usd_m == 25.0


def test_indian_acquirer_of_foreign_target_is_odi():
    e = extract("Tata Steel acquires UK-based Widget Corp for $120 million")
    assert e.direction == "ODI" and e.deal_type == "acquisition"
    assert names(e, "India") == {"Tata Steel"}
    foreign = [x for x in e.entities if x["origin"] == "Foreign"]
    assert foreign[0]["name"] == "Widget Corp" and foreign[0]["country"] == "United Kingdom"


def test_nationality_prefix_and_euro_amount():
    e = extract("Infosys acquires German firm in-tech for €450 million")
    assert e.direction == "ODI"
    assert names(e, "Foreign") == {"in-tech"}
    assert e.amount_inr_cr == pytest.approx(450 * 92.0 / 10)


def test_investors_found_in_article_body():
    e = extract(
        "Agritech platform FarmKart bags ₹45 crore in pre-Series A round",
        "The round was led by Omnivore and Blume Ventures, with participation from angels.",
    )
    assert e.direction == "Domestic"
    assert {"Omnivore", "Blume Ventures"} <= names(e, "India")


def test_fdi_policy_news_is_kept():
    e = extract("Govt approves FDI proposals worth Rs 1,500 crore")
    assert e.relevant and e.direction == "FDI" and e.amount_inr_cr == 1500.0


def test_possessive_company_name_kept():
    e = extract("Byju's raises $250 Mn from Davidson Kempner")
    assert "Byju's" in {x["name"] for x in e.entities}


def test_unrelated_news_is_dropped():
    assert not is_candidate("PM inaugurates new highway in Gujarat")
    assert not extract("PM inaugurates new highway in Gujarat").relevant


def test_summary_is_two_sentences():
    text = "First sentence here about the deal. Second one adds detail. Third is dropped."
    assert make_summary(text, []) == "First sentence here about the deal. Second one adds detail."
