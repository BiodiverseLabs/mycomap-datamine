from geo_world import Names

REGIONS = {"China": "Asia", "Australia": "Oceania", "Spain": "Europe", "Turkey": "Asia", "Mongolia": "Asia",
           "United Kingdom": "Europe", "Viet Nam": "Asia", "Papua New Guinea": "Oceania", "Guinea": "Africa",
           "India": "Asia", "Germany": "Europe", "USA": "North America"}
STATES = [{"admin": "China", "name": "Yunnan"}, {"admin": "Australia", "name": "Queensland", "postal": "QL"},
          {"admin": "Spain", "name": "Navarra"}, {"admin": "United States of America", "name": "Michigan", "postal": "MI"}]
N = Names(REGIONS, STATES)


def test_place_text():
    assert N.from_text("China: Yunnan, Kunming") == ("China", "Asia")
    assert N.from_text("Kunming, China") == ("China", "Asia")
    assert N.from_text("Yunnan Province") == ("China", "Asia")
    assert N.from_text("Vietnam") == ("Viet Nam", "Asia")
    assert N.from_text("Michigan") == ("USA", "North America")
    assert N.from_text("Antarctica: Ross Island") == ("Antarctica", "Antarctica")
    assert N.from_text("south pacific ocean, station 4") == ("South Pacific Ocean", "Ocean")
    assert N.from_text("not applicable") == (None, None)
    assert N.from_text("field 7") == (None, None)


def test_state():
    assert N.state("China: Yunnan province", "China") == "Yunnan"
    assert N.state("Australia: north Queensland", "Australia") == "Queensland"
    assert N.state("Germany: Halle", "Germany") is None


def test_study_text():
    assert N.from_study("Soil fungi of alpine meadows in Germany") == "Germany"
    assert N.from_study("Forests of Inner Mongolia") == "China"
    assert N.from_study("Roots in New South Wales") == "Australia"
    assert N.from_study("Soils of Papua New Guinea") == "Papua New Guinea"
    assert N.from_study("Fungi from Germany and India") is None
    assert N.from_study("The gut of wild turkey, Turkey") is None
    assert N.from_study("Sequenced at the University of Germany") is None
    assert N.from_study("Guinea pig gut") is None
