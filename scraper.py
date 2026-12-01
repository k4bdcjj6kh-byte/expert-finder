from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


MAX_PAGE_BYTES = 2_000_000
FETCH_TIMEOUT_SECONDS = 10


class ScrapeError(Exception):
    """An expected, user-displayable problem fetching a public page."""


@dataclass(frozen=True)
class Expert:
    name: str
    role: str
    organization: str
    source_url: str

    @property
    def identity_key(self) -> str:
        return f"{self.name.casefold().strip()}|{self.organization.casefold().strip()}"


def validate_public_url(url: str) -> str:
    value = url.strip()
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as error:
        raise ScrapeError("Enter a valid public web address.") from error

    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ScrapeError("Enter a public URL beginning with http:// or https://.")
    if parsed.username or parsed.password:
        raise ScrapeError("URLs containing a username or password are not supported.")

    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise ScrapeError("The URL must point to a publicly reachable website.")

    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None
    if literal_ip and not literal_ip.is_global:
        raise ScrapeError("The URL must point to a publicly reachable website.")

    try:
        addresses = socket.getaddrinfo(host, port or (443 if parsed.scheme == "https" else 80))
    except OSError as error:
        raise ScrapeError("That website could not be reached. Check the address and try again.") from error

    if not addresses or any(
        not ipaddress.ip_address(address[4][0].split("%", 1)[0]).is_global
        for address in addresses
    ):
        raise ScrapeError("The URL must point to a publicly reachable website.")
    return value


class _PublicRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        target = urljoin(request.full_url, new_url)
        validate_public_url(target)
        return super().redirect_request(request, response, code, message, headers, target)


def fetch_public_html(url: str) -> str:
    safe_url = validate_public_url(url)
    request = Request(
        safe_url,
        headers={
            "User-Agent": "ExpertFinder/1.0 (public speaker listing)",
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    opener = build_opener(_PublicRedirectHandler())
    try:
        with opener.open(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            content_type = response.headers.get_content_type()
            if content_type not in {"text/html", "application/xhtml+xml"}:
                raise ScrapeError("The address did not return an HTML page.")
            content = response.read(MAX_PAGE_BYTES + 1)
            charset = response.headers.get_content_charset() or "utf-8"
    except HTTPError as error:
        raise ScrapeError(
            f"The website returned an error (HTTP {error.code}). Check the address and try again."
        ) from error
    except (URLError, TimeoutError, OSError) as error:
        raise ScrapeError("The website could not be fetched. Please try again later.") from error

    if len(content) > MAX_PAGE_BYTES:
        raise ScrapeError("The page is too large to process (maximum 2 MB).")
    try:
        return content.decode(charset, errors="replace")
    except LookupError as error:
        raise ScrapeError("The page uses an unsupported text encoding.") from error


class _SpaceFoundationSpeakerParser(HTMLParser):
    def __init__(self, source_url: str):
        super().__init__(convert_charrefs=True)
        self.source_url = source_url
        self.depth = 0
        self.fields: dict[str, list[str] | str] | None = None
        self.capture: str | None = None
        self.capture_text: list[str] = []
        self.experts: list[Expert] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        if tag == "div" and self.fields is None and "sf-event-single-speaker" in classes:
            self.fields = {"name": "", "paragraphs": []}
            self.depth = 1
            return

        if self.fields is None:
            return
        if tag == "div":
            self.depth += 1
        if tag == "h3":
            self._start_capture("name")
        elif tag == "p":
            self._start_capture("paragraph")

    def handle_endtag(self, tag: str) -> None:
        if self.fields is None:
            return
        if tag == self.capture:
            text = " ".join(" ".join(self.capture_text).split())
            if self.capture == "h3":
                self.fields["name"] = text
            elif self.capture == "p":
                paragraphs = self.fields["paragraphs"]
                if isinstance(paragraphs, list):
                    paragraphs.append(text)
            self.capture = None
            self.capture_text = []
        if tag == "div":
            self.depth -= 1
            if self.depth == 0:
                self._finish_card()

    def handle_data(self, data: str) -> None:
        if self.capture:
            self.capture_text.append(data)

    def _start_capture(self, field: str) -> None:
        self.capture = "h3" if field == "name" else "p"
        self.capture_text = []

    def _finish_card(self) -> None:
        if self.fields is None:
            return
        name = str(self.fields["name"]).strip()
        paragraphs = self.fields["paragraphs"]
        values = paragraphs if isinstance(paragraphs, list) else []
        role = values[0].strip() if values else ""
        organization = values[1].strip() if len(values) > 1 else ""
        if name and (role or organization):
            self.experts.append(Expert(name, role, organization, self.source_url))
        self.fields = None
        self.capture = None
        self.capture_text = []


class _SpeakerSectionParser(HTMLParser):
    def __init__(self, source_url: str):
        super().__init__(convert_charrefs=True)
        self.source_url = source_url
        self.in_speaker_section = False
        self.capture: str | None = None
        self.capture_text: list[str] = []
        self.pending_name = ""
        self.experts: list[Expert] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"h2", "h3", "p"}:
            self.capture = tag
            self.capture_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag != self.capture:
            return
        text = " ".join(" ".join(self.capture_text).split())
        if tag == "h2":
            self.in_speaker_section = text.casefold() in {"speaker", "speakers", "expert", "experts"}
            self.pending_name = ""
        elif self.in_speaker_section and tag == "h3":
            self.pending_name = text
        elif self.in_speaker_section and tag == "p" and self.pending_name and text:
            if "," in text:
                role, organization = (part.strip() for part in text.split(",", 1))
            else:
                role, organization = text, ""
            self.experts.append(
                Expert(self.pending_name, role, organization, self.source_url)
            )
            self.pending_name = ""
        self.capture = None
        self.capture_text = []

    def handle_data(self, data: str) -> None:
        if self.capture:
            self.capture_text.append(data)


def extract_experts(html: str, source_url: str) -> list[Expert]:
    parser = _SpaceFoundationSpeakerParser(source_url)
    parser.feed(html)
    parser.close()
    found = parser.experts
    if not found:
        section_parser = _SpeakerSectionParser(source_url)
        section_parser.feed(html)
        section_parser.close()
        found = section_parser.experts

    seen: set[str] = set()
    experts: list[Expert] = []
    for expert in found:
        if expert.identity_key not in seen:
            seen.add(expert.identity_key)
            experts.append(expert)
    return experts


def scrape_experts(url: str) -> list[Expert]:
    html = fetch_public_html(url)
    experts = extract_experts(html, url)
    return experts
