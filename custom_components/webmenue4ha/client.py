"""Read-only client for the NTC "WebMenü" school meal portal (ASP.NET WebForms).

SAFETY: This client is strictly read-only. It only ever sends
  * the login postback, and
  * the "next week" postback (ctl00$MainContent$ctl03).
The "order" postback (ctl00$MainContent$ctl01) is deliberately not part of the
whitelist below and must never be added.
"""
from __future__ import annotations

import asyncio
import logging
import re
import textwrap
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from urllib.parse import urlsplit

import aiohttp
from bs4 import BeautifulSoup

_LOGGER = logging.getLogger(__name__)

PATH_LOGIN = "/webmenue/login.aspx"
PATH_BILLOFFARE = "/webmenue/BillofFare.aspx"

TARGET_LOGIN = "ctl00$MainContent$btnlogin"
TARGET_NEXT_WEEK = "ctl00$MainContent$ctl03"
# Only these postback targets may ever be sent. ctl01 (= order button) is NOT allowed.
_ALLOWED_WEEK_TARGETS = {TARGET_NEXT_WEEK}

DEFAULT_WEEKS_AHEAD = 3  # calendar weeks incl. the week the portal shows first
MAX_WEEKS_AHEAD = 8

_USER_AGENT = "HomeAssistant-WebMenue/0.1 (read-only)"
_REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)
_PAUSE_BETWEEN_REQUESTS = 0.5  # seconds, be gentle with the portal


# Everything in round brackets is treated as additives/allergens ("(a1,c,g)").
_RE_BRACKETS = re.compile(r"\s*\([^)]*\)")
# Short title = menu text up to the first of: comma, semicolon, " / ", " dazu ", " mit ".
_RE_TITLE_SPLIT = re.compile(r",|;|\s/\s|\sdazu\s|\smit\s")


def mask(value: str | None) -> str:
    """Mask a name or ID for logs: keep first and last character, others become '*'."""
    if not value:
        return ""
    if len(value) <= 2:
        return "*" * len(value)
    return f"{value[0]}{'*' * (len(value) - 2)}{value[-1]}"


class WebMenueError(Exception):
    """Base error."""


class WebMenueConnectionError(WebMenueError):
    """Portal not reachable or returned an HTTP error."""


class WebMenueAuthError(WebMenueError):
    """Login rejected or session lost."""


class WebMenueProtocolError(WebMenueError):
    """Portal behaves differently than expected (e.g. challenge-response login)."""


@dataclass
class Offer:
    """One orderable menu item on one day."""

    id: str
    date: date
    weekday: str
    group: str
    text: str  # full menu text as shown by the portal
    text_clean: str  # same without anything in round brackets (additives)
    title: str  # short title for calendars etc. (always without additives)
    price: float | None
    ordered: bool
    editable: bool  # True = order deadline not yet expired ("fristok")
    order_deadline: datetime | None
    cancel_deadline: datetime | None


@dataclass
class ParsedPage:
    """Result of parsing one portal page."""

    logged_in: bool = False
    wmid: str | None = None
    username: str | None = None
    balance: float | None = None
    offers: list[Offer] = field(default_factory=list)
    has_next_week: bool = False
    encoding: str = "utf-8"  # charset the portal page declares (forms are sent in the same one)
    skipped_cards: list[str] = field(default_factory=list)  # e.g. public holiday placeholders
    form_fields: dict[str, str] = field(default_factory=dict)


@dataclass
class PortalData:
    """Everything the integration needs from one update."""

    wmid: str
    username: str
    balance: float | None
    offers: list[Offer]
    fetched_at: datetime


def parse_page(raw: bytes) -> ParsedPage:
    """Parse a portal page (login page or BillofFare page).

    Pass the raw bytes: BeautifulSoup picks the charset (ISO-8859-15) from the
    <meta> tag, so umlauts and the euro sign survive.
    """
    soup = BeautifulSoup(raw, "html.parser")
    page = ParsedPage()
    page.encoding = (soup.original_encoding or "utf-8").lower()

    # --- generic form fields, mirrors what a browser would submit -------------
    form = soup.find("form", id="form1")
    if form is not None:
        for el in form.find_all(["input", "select", "textarea"]):
            name = el.get("name")
            if not name or el.has_attr("disabled"):
                continue
            if el.name == "input":
                input_type = (el.get("type") or "text").lower()
                if input_type in ("submit", "button", "image", "file", "reset"):
                    continue
                if input_type in ("checkbox", "radio"):
                    if el.has_attr("checked"):
                        page.form_fields[name] = el.get("value") or "on"
                    continue
                page.form_fields[name] = el.get("value") or ""
            elif el.name == "select":
                selected = el.find("option", selected=True) or el.find("option")
                page.form_fields[name] = (selected.get("value") or "") if selected else ""
            else:
                page.form_fields[name] = el.get_text()

    # --- person block ---------------------------------------------------------
    person = soup.select_one("div.orderperson")
    page.logged_in = person is not None
    if person is not None:
        # Saved browser pages contain span.original (added by JavaScript); the raw
        # server HTML may only have plain text inside span.wmid, so fall back to that.
        wmid_el = person.select_one("span.wmid")
        if wmid_el is not None:
            original_el = wmid_el.select_one("span.original")
            page.wmid = (original_el or wmid_el).get_text(strip=True) or None
            if page.wmid is None:
                _LOGGER.debug("WebMenue ID element is empty (classes=%s)", wmid_el.get("class"))
        user_el = person.select_one("span.username")
        page.username = user_el.get_text(strip=True) if user_el else None
        balance_el = person.select_one("span.user-current-balance")
        if balance_el is not None:
            m = re.search(r"-?\d[\d.]*,\d{2}", balance_el.get_text())
            if m:
                page.balance = float(m.group().replace(".", "").replace(",", "."))

    # --- week navigation ------------------------------------------------------
    next_el = soup.select_one("a.week-next")
    page.has_next_week = bool(next_el and TARGET_NEXT_WEEK in (next_el.get("href") or ""))

    # --- menu cards -----------------------------------------------------------
    # The order/cancel deadlines are not inside the card but in a sibling detail modal.
    modals = {m.get("id"): m for m in soup.select("div.billoffareitemdetailsmodal")}
    for card in soup.select("li.card.item"):
        classes = card.get("class", [])
        date_el = card.select_one(".billoffaredate .date")
        if date_el is None:
            continue
        try:
            day = datetime.strptime(date_el.get_text(strip=True), "%d.%m.%Y").date()
        except ValueError:
            # Probably a placeholder card without a menu (holidays etc.) - not an offer.
            skipped_text = " ".join(card.get_text().split())[:160]
            page.skipped_cards.append(skipped_text)
            _LOGGER.debug(
                "Skipping card without valid date: classes=%s text=%r",
                " ".join(classes),
                skipped_text,
            )
            continue

        weekday_el = card.select_one(".billoffaredate .weekday")
        group_el = card.select_one(".billoffaredaygroup")
        text_el = card.select_one(".billoffaretext")
        price_el = card.select_one(".card-content .price")
        price = None
        if price_el is not None:
            m = re.search(r"\d+,\d{2}", price_el.get_text())
            if m:
                price = float(m.group().replace(",", "."))

        card_id = card.get("id") or ""
        modal = modals.get(f"modal-billoffareitemdetails-{card_id}")
        deadlines: dict[str, datetime | None] = {"lastorderdate": None, "lastdeorderdate": None}
        for key in deadlines:
            if modal is None:
                break
            d_el = modal.select_one(f".{key} .date")
            t_el = modal.select_one(f".{key} .time")
            if d_el is not None and t_el is not None:
                try:
                    deadlines[key] = datetime.strptime(
                        f"{d_el.get_text(strip=True)} {t_el.get_text(strip=True).replace('Uhr', '').strip()}",
                        "%d.%m.%Y %H:%M",
                    )
                except ValueError:
                    _LOGGER.warning("Unparsable deadline for %s", key)

        raw_text = " ".join(text_el.get_text().split()) if text_el else ""
        clean_text = " ".join(_RE_BRACKETS.sub("", raw_text).split())
        title = _RE_TITLE_SPLIT.split(clean_text, maxsplit=1)[0].strip() or clean_text
        title = textwrap.shorten(title, width=45, placeholder="…")

        page.offers.append(
            Offer(
                id=card_id[2:] if card_id.startswith("id") else card_id,
                date=day,
                weekday=weekday_el.get_text(strip=True) if weekday_el else "",
                group=" ".join(group_el.get_text().split()) if group_el else "",
                text=raw_text,
                text_clean=clean_text,
                title=title,
                price=price,
                # "notordered" is a separate class token, so this is exact
                ordered="ordered" in classes,
                editable="fristok" in classes,
                order_deadline=deadlines["lastorderdate"],
                cancel_deadline=deadlines["lastdeorderdate"],
            )
        )

    return page


class WebMenueClient:
    """Async read-only client. One instance per child (own login, own cookie jar)."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str,
        username: str,
        password: str,
    ) -> None:
        """Initialise. The session must NOT share cookies with other clients."""
        url = base_url.strip()
        if "://" not in url:
            url = f"https://{url}"
        parts = urlsplit(url)
        # Only scheme and host (+ port) are used; a path like /webmenue/login.aspx, a
        # query string or user info in the address are dropped on purpose.
        host = parts.hostname or ""
        port = f":{parts.port}" if parts.port else ""
        self._origin = f"{parts.scheme}://{host}{port}"
        self._session = session
        self._username = username
        self._password = password
        self._log_name = mask(username)  # the real login name must never appear in logs
        self._headers = {"User-Agent": _USER_AGENT}

    async def async_login(self) -> None:
        """Log in (fresh cookie jar). Raises WebMenueAuthError on rejected credentials."""
        login_url = f"{self._origin}{PATH_LOGIN}"
        started = time.monotonic()
        self._session.cookie_jar.clear()
        _LOGGER.debug("Login for %s: cookie jar cleared, GET %s", self._log_name, login_url)
        try:
            async with self._session.get(
                login_url, headers=self._headers, timeout=_REQUEST_TIMEOUT
            ) as resp:
                resp.raise_for_status()
                _LOGGER.debug(
                    "Login page received: HTTP %s, %s, %.1fs",
                    resp.status,
                    resp.headers.get("Content-Type", "unknown content type"),
                    time.monotonic() - started,
                )
                login_page = parse_page(await resp.read())
            # Field NAMES only - never values (viewstate, password, cookies).
            _LOGGER.debug(
                "Login page parsed: %d form fields (%s)",
                len(login_page.form_fields),
                ", ".join(sorted(login_page.form_fields)),
            )

            # Never send credentials to a page that is not a WebMenü login page
            # (typo in the URL, wrong site, captive portal, ...).
            if (
                "ctl00$MainContent$txtLogin" not in login_page.form_fields
                or "ctl00$MainContent$txtPassword" not in login_page.form_fields
            ):
                raise WebMenueProtocolError(
                    "The address does not serve a WebMenü login page; credentials were not sent"
                )

            crypted = [
                v for k, v in login_page.form_fields.items() if k.endswith("txtCrypted")
            ]
            if crypted and crypted[0] == "true":
                raise WebMenueProtocolError(
                    "Portal requires challenge-response login (txtCrypted=true), not implemented"
                )

            data = dict(login_page.form_fields)
            data["__EVENTTARGET"] = TARGET_LOGIN
            data["__EVENTARGUMENT"] = ""
            data["ctl00$MainContent$txtLogin"] = self._username
            data["ctl00$MainContent$txtPassword"] = self._password

            _LOGGER.debug(
                "Sending login postback to %s (user %s, password not logged)",
                login_url,
                self._log_name,
            )
            # Browsers submit forms in the charset of the page (ISO-8859-15 here), so
            # umlauts or the euro sign in a password are encoded the same way.
            async with self._session.post(
                login_url,
                data=aiohttp.FormData(data, charset=login_page.encoding),
                headers=self._headers,
                timeout=_REQUEST_TIMEOUT,
            ) as resp:
                resp.raise_for_status()
                _LOGGER.debug(
                    "Login response: HTTP %s, final path %s, %.1fs since start",
                    resp.status,
                    resp.url.path,
                    time.monotonic() - started,
                )
                after_login = parse_page(await resp.read())
        except UnicodeEncodeError as err:
            raise WebMenueAuthError(
                "Login name or password contains characters the portal cannot receive"
            ) from err
        except aiohttp.ClientError as err:
            raise WebMenueConnectionError(f"Cannot reach portal: {err}") from err
        except asyncio.TimeoutError as err:
            raise WebMenueConnectionError("Timeout while contacting portal") from err

        if not after_login.logged_in:
            _LOGGER.debug("Login rejected for %s: portal returned the login page again", self._log_name)
            raise WebMenueAuthError("Login rejected (login page returned again)")
        _LOGGER.debug(
            "Login successful: user %s, WebMenue ID %s, took %.1fs",
            mask(after_login.username),
            mask(after_login.wmid),
            time.monotonic() - started,
        )

    async def async_fetch(self, weeks_ahead: int = DEFAULT_WEEKS_AHEAD) -> PortalData:
        """Log in, read the current week plus following weeks. Read-only."""
        started = time.monotonic()
        requested = int(weeks_ahead)
        weeks_ahead = max(1, min(requested, MAX_WEEKS_AHEAD))
        _LOGGER.debug(
            "Fetch started for %s: %d week(s) requested (%d after limiting to 1-%d)",
            self._log_name,
            requested,
            weeks_ahead,
            MAX_WEEKS_AHEAD,
        )
        await self.async_login()

        billoffare_url = f"{self._origin}{PATH_BILLOFFARE}"
        pages: list[ParsedPage] = []
        try:
            week_started = time.monotonic()
            async with self._session.get(
                billoffare_url, headers=self._headers, timeout=_REQUEST_TIMEOUT
            ) as resp:
                resp.raise_for_status()
                _LOGGER.debug("Week 1: GET %s -> HTTP %s", PATH_BILLOFFARE, resp.status)
                pages.append(parse_page(await resp.read()))
            if not pages[0].logged_in:
                raise WebMenueAuthError("Session not valid after login")
            first_days = sorted({o.date for o in pages[0].offers})
            _LOGGER.debug(
                "Week 1 parsed in %.1fs: %d offers on %d day(s) %s, %d ordered, "
                "%d skipped card(s) %s, next-week link: %s",
                time.monotonic() - week_started,
                len(pages[0].offers),
                len(first_days),
                f"{first_days[0]}..{first_days[-1]}" if first_days else "-",
                sum(1 for o in pages[0].offers if o.ordered),
                len(pages[0].skipped_cards),
                sorted(set(pages[0].skipped_cards)) if pages[0].skipped_cards else "",
                pages[0].has_next_week,
            )

            for week_no in range(2, weeks_ahead + 1):
                previous = pages[-1]
                if not previous.has_next_week:
                    _LOGGER.debug("No next-week link on week %d, stopping", week_no - 1)
                    break

                data = dict(previous.form_fields)
                data["__EVENTTARGET"] = TARGET_NEXT_WEEK
                data["__EVENTARGUMENT"] = ""
                if data["__EVENTTARGET"] not in _ALLOWED_WEEK_TARGETS:
                    raise RuntimeError("Refusing to send a non-whitelisted postback")

                await asyncio.sleep(_PAUSE_BETWEEN_REQUESTS)
                week_started = time.monotonic()
                _LOGGER.debug(
                    "Week %d: POST %s (target %s, %d form fields sent)",
                    week_no,
                    PATH_BILLOFFARE,
                    TARGET_NEXT_WEEK,
                    len(data),
                )
                async with self._session.post(
                    billoffare_url,
                    data=aiohttp.FormData(data, charset=previous.encoding),
                    headers=self._headers,
                    timeout=_REQUEST_TIMEOUT,
                ) as resp:
                    resp.raise_for_status()
                    _LOGGER.debug("Week %d: HTTP %s", week_no, resp.status)
                    page = parse_page(await resp.read())
                if not page.logged_in:
                    raise WebMenueAuthError("Session lost while paging through weeks")

                known = [o.date for p in pages for o in p.offers]
                if page.offers and known and min(o.date for o in page.offers) <= max(known):
                    _LOGGER.debug("Week %d does not advance, stopping", week_no)
                    break
                pages.append(page)
                week_days = sorted({o.date for o in page.offers})
                _LOGGER.debug(
                    "Week %d parsed in %.1fs: %d offers on %d day(s) %s, %d ordered, "
                    "%d skipped card(s) %s, next-week link: %s",
                    week_no,
                    time.monotonic() - week_started,
                    len(page.offers),
                    len(week_days),
                    f"{week_days[0]}..{week_days[-1]}" if week_days else "-",
                    sum(1 for o in page.offers if o.ordered),
                    len(page.skipped_cards),
                    sorted(set(page.skipped_cards)) if page.skipped_cards else "",
                    page.has_next_week,
                )
        except aiohttp.ClientError as err:
            raise WebMenueConnectionError(f"Cannot reach portal: {err}") from err
        except asyncio.TimeoutError as err:
            raise WebMenueConnectionError("Timeout while contacting portal") from err

        first = pages[0]
        _LOGGER.debug(
            "Fetch finished for %s: %d week(s), %d offers, balance %s, total %.1fs",
            self._log_name,
            len(pages),
            sum(len(p.offers) for p in pages),
            first.balance,
            time.monotonic() - started,
        )
        offers = sorted(
            (o for p in pages for o in p.offers), key=lambda o: (o.date, o.group, o.id)
        )
        return PortalData(
            wmid=first.wmid or "",
            username=first.username or "",
            balance=first.balance,
            offers=offers,
            fetched_at=datetime.now(),
        )
