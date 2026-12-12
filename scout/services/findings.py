"""Catalogue of everything the checker can report.

Each finding has the points it adds to the lead score, a short title for
you, and owner-friendly text used on the public audit page: why it matters
and what fixing it involves. Change the points here to tune the score.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class FindingInfo:
    code: str
    points: int
    title: str
    why: str
    fix: str


NO_WEBSITE = "no_website"
SITE_DOWN = "site_down"
SSL_INVALID = "ssl_invalid"
NO_MOBILE_VIEWPORT = "no_mobile_viewport"
NO_HTTPS = "no_https"
SLOW_MOBILE = "slow_mobile"
SSL_EXPIRING = "ssl_expiring"
OLD_COPYRIGHT = "old_copyright"
NO_CONTACT_PATH = "no_contact_path"
OUTDATED_TECH = "outdated_tech"

_ALL = [
    FindingInfo(
        NO_WEBSITE, 40, "No website found",
        "Most customers look a business up online before calling or visiting. Without a website, "
        "they only see what directories and map listings show, and often choose a competitor who has one.",
        "A simple, fast website with your services, opening hours, location and a way to get in touch "
        "can usually be live within one to two weeks.",
    ),
    FindingInfo(
        SITE_DOWN, 35, "Website does not load",
        "Visitors who reach an error page usually leave straight away, and search engines lower "
        "the ranking of sites that fail to load.",
        "Usually a hosting, domain renewal or server configuration problem. The cause can normally "
        "be found and fixed within a day.",
    ),
    FindingInfo(
        SSL_INVALID, 25, "Security certificate is invalid or expired",
        "Browsers show a full-page 'Not secure' warning before visitors reach the site. Most people "
        "turn back at that point, especially on booking or payment pages.",
        "Install or renew the certificate. Free certificates (Let's Encrypt) renew automatically "
        "once set up correctly. Typically under an hour of work.",
    ),
    FindingInfo(
        NO_MOBILE_VIEWPORT, 20, "Site is not set up for phones",
        "Most visitors now arrive on a phone. Pages without a mobile layout appear tiny and need "
        "zooming, which makes it hard to read, call or book.",
        "Add a responsive layout. For small sites this can be a theme update; older sites may need "
        "a redesign.",
    ),
    FindingInfo(
        NO_HTTPS, 15, "Site does not use HTTPS",
        "Browsers label plain HTTP pages 'Not secure', and any form data (names, phone numbers) "
        "travels unencrypted.",
        "Add a free certificate and redirect all pages to HTTPS. Usually under an hour.",
    ),
    FindingInfo(
        SLOW_MOBILE, 15, "Slow on mobile",
        "Google's own test gives the mobile version a low performance score. Slow pages lose "
        "visitors before they finish loading and rank lower in search.",
        "Compress images, remove unused scripts and enable caching. Often a few hours of work for "
        "a large improvement.",
    ),
    FindingInfo(
        SSL_EXPIRING, 10, "Security certificate expires soon",
        "When it expires, every visitor will see a security warning until it is renewed.",
        "Renew now and set up automatic renewal so it never lapses.",
    ),
    FindingInfo(
        OLD_COPYRIGHT, 10, "Website looks out of date",
        "An old copyright year suggests the site has not been updated in years, which makes "
        "visitors wonder whether the business is still active.",
        "Update the footer to show the current year automatically, and review prices, opening "
        "hours and photos at the same time.",
    ),
    FindingInfo(
        NO_CONTACT_PATH, 10, "No online way to get in touch or book",
        "Visitors who want to act right away, often outside opening hours, cannot send a message "
        "or book, so the enquiry is lost.",
        "Add a contact form, an online booking page or a WhatsApp button. Booking systems can also "
        "send automatic reminders.",
    ),
    FindingInfo(
        OUTDATED_TECH, 10, "Outdated website software",
        "Old versions of website software miss security fixes, which makes the site easier to "
        "hack and slower to load.",
        "Update the software and plugins, or move to a maintained platform. Back up the site first.",
    ),
]

FINDINGS = {f.code: f for f in _ALL}

MAX_SCORE = 100


def points_for(code):
    info = FINDINGS.get(code)
    return info.points if info else 0
