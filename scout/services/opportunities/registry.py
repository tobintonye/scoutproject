"""The list of opportunity sources, with what each needs and how often it may be read."""

from dataclasses import dataclass, field
from typing import Callable

from . import sources as s


@dataclass(frozen=True)
class Source:
    key: str
    label: str
    homepage: str
    fetch: Callable
    kinds: tuple
    min_hours: float = 6
    requires: tuple = field(default_factory=tuple)
    note: str = ""
    # True when the source's own rules limit how often it may be read, so
    # "Read now" must wait the full interval too (Remotive: 4 reads a day).
    strict: bool = False

    def missing(self, cfg):
        return [name for name in self.requires if not cfg.get(name)]


SOURCES = {src.key: src for src in [
    Source("remotive", "Remotive", "https://remotive.com", s.remotive, (s.DEV,), min_hours=6, strict=True,
           note="Remote developer jobs. Listings arrive 24 hours late; read at most 4 times a day."),
    Source("jobicy", "Jobicy", "https://jobicy.com", s.jobicy, (s.DEV,),
           note="Remote jobs, searched with your developer terms."),
    Source("himalayas", "Himalayas", "https://himalayas.app", s.himalayas, (s.DEV,),
           note="Remote jobs, searched with your developer terms."),
    Source("arbeitnow", "Arbeitnow", "https://www.arbeitnow.com", s.arbeitnow, (s.DEV, s.MANUAL),
           note="Germany, EU and UK jobs from company hiring systems."),
    Source("hn_hiring", "Hacker News: Who is hiring?", "https://news.ycombinator.com", s.hn_hiring, (s.DEV,),
           min_hours=12, note="Monthly thread; posts that mention your skills."),
    Source("hn_freelance", "Hacker News: Seeking freelancer", "https://news.ycombinator.com", s.hn_freelance,
           (s.HELP,), min_hours=12, note="Monthly thread; people looking to hire a freelancer."),
    Source("contracts_finder", "Contracts Finder (UK)", "https://www.contractsfinder.service.gov.uk",
           s.contracts_finder, (s.TENDER,), note="UK public sector tenders, mostly smaller contracts."),
    Source("find_a_tender", "Find a Tender (UK)", "https://www.find-tender.service.gov.uk", s.find_a_tender,
           (s.TENDER,), note="UK public sector tenders above the threshold."),
    Source("world_bank", "World Bank procurement", "https://projects.worldbank.org", s.world_bank, (s.TENDER,),
           min_hours=12, note="Tenders on World Bank-funded projects worldwide, including Nigeria and Africa."),
    Source("sam_gov", "SAM.gov (US)", "https://sam.gov", s.sam_gov, (s.TENDER,), min_hours=12,
           requires=("SAM_GOV_API_KEY",), note="US federal tenders for custom software. Free key from sam.gov."),
    Source("adzuna", "Adzuna", "https://www.adzuna.com", s.adzuna, (s.MANUAL, s.DEV), min_hours=12,
           requires=("ADZUNA_APP_ID", "ADZUNA_APP_KEY"),
           note="Local jobs in the countries you choose; finds manual-work roles to automate. Free key."),
]}
