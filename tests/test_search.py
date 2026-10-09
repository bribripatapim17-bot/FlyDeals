import pytest

from flightbot.search import MIN_VALID_PRICE, SearchError, _reject_form, parse_offers

from conftest import google_page


def test_parse_reads_best_and_other_sections(entry, leg):
    best = [entry(79, ["Vueling"], [leg("LYS", "BCN", 95)])]
    other = [entry(167, ["Lufthansa"], [leg("LYS", "FRA", 70), leg("FRA", "BCN", 135)])]
    offers = parse_offers(google_page(best, other))

    assert [o.price for o in offers] == [79, 167]
    assert offers[0].stops == 0 and offers[0].route == "LYS > BCN"
    assert offers[1].stops == 1 and offers[1].route == "LYS > FRA > BCN"
    assert offers[1].flight_minutes == 205
    assert offers[0].airlines == ("Vueling",)


def test_parse_skips_absurd_prices_and_malformed_entries(entry, leg):
    best = [entry(MIN_VALID_PRICE - 1, ["X"], [leg("LYS", "BCN", 90)]), ["garbage"], entry(120, ["Y"], [leg("LYS", "BCN", 90)])]
    offers = parse_offers(google_page(best, None))
    assert [o.price for o in offers] == [120]


def test_parse_no_flights_and_unexpected_page():
    assert parse_offers(google_page(None, None, error=True)) == []
    with pytest.raises(SearchError):
        parse_offers("<html><body>Avant de continuer</body></html>")


CONSENT = """
<form jsaction="JIbuQc:fN3dRc(tWT92d)" action="https://consent.google.com/save" method="POST">
  <input type="hidden" name="gl" value="FR"><input type="hidden" name="continue" value="https://www.google.com/travel/flights?tfs=AB&amp;hl=fr">
  <input type="hidden" name="set_eom" value="true"><button>Tout refuser</button></form>
<form action="https://consent.google.com/save" method="POST">
  <input type="hidden" name="gl" value="FR"><input type="hidden" name="set_sc" value="true">
  <input type="hidden" name="set_eom" value="false"><button>Tout accepter</button></form>
"""


def test_reject_form_picks_reject_all_not_accept():
    action, fields = _reject_form(CONSENT)
    assert action == "https://consent.google.com/save"
    assert fields["set_eom"] == "true" and "set_sc" not in fields
    assert fields["continue"] == "https://www.google.com/travel/flights?tfs=AB&hl=fr"


def test_reject_form_missing_returns_none():
    assert _reject_form("<html>rien</html>") is None
