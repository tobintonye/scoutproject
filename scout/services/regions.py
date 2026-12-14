"""Which continent a country is in, to pick the right regional map server.

The dresel.systems Overpass service keeps one database per continent, using
Geofabrik's continent extracts. Sending a Nigerian search to its European
database returns nothing, so every search must go to the matching region.
"""

_CONTINENTS = {
    "europe": (
        "AD AL AT BA BE BG BY CH CY CZ DE DK EE ES FI FO FR GB GG GI GR HR HU IE IM IS IT JE LI LT LU "
        "LV MC MD ME MK MT NL NO PL PT RO RS RU SE SI SK SM TR UA VA XK"
    ),
    "africa": (
        "AO BF BI BJ BW CD CF CG CI CM CV DJ DZ EG EH ER ET GA GH GM GN GQ GW KE KM LR LS LY MA MG ML "
        "MR MU MW MZ NA NE NG RE RW SC SD SH SL SN SO SS ST SZ TD TG TN TZ UG YT ZA ZM ZW"
    ),
    "north_america": "BM CA GL MX PM US",
    "central_america": (
        "AG AI AW BB BL BQ BS BZ CR CU CW DM DO GD GP GT HN HT JM KN KY LC MF MQ MS NI PA PR SV SX TC "
        "TT VC VG VI"
    ),
    "south_america": "AR BO BR CL CO EC FK GF GY PE PY SR UY VE",
    "asia": (
        "AE AF AM AZ BD BH BN BT CN GE HK ID IL IN IQ IR JO JP KG KH KP KR KW KZ LA LB LK MM MN MO MV "
        "MY NP OM PH PK PS QA SA SG SY TH TJ TL TM TW UZ VN YE"
    ),
    "oceania": "AU CK FJ FM KI MH NC NR NU NZ PF PG PW SB TO TV VU WS",
}

COUNTRY_CONTINENT = {code: name for name, codes in _CONTINENTS.items() for code in codes.split()}

# Path of each regional database on ovp.dresel.systems.
DRESEL_PATHS = {
    "europe": "/api/interpreter",
    "north_america": "/api-na/interpreter",
    "central_america": "/api-ca/interpreter",
    "south_america": "/api-sa/interpreter",
    "asia": "/api-as/interpreter",
    "africa": "/api-af/interpreter",
    "oceania": "/api-oc/interpreter",
}


def continent_of(country):
    return COUNTRY_CONTINENT.get((country or "").upper())
