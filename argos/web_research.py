import http.client
import ipaddress
import logging
import re
import socket
import ssl
from dataclasses import dataclass
from email.message import Message
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit

from ddgs import DDGS
from ddgs.exceptions import DDGSException


LOGGER = logging.getLogger("argos.web")
MAX_QUERY_LENGTH = 300
MAX_RESULTS = 5
MAX_PAGES = 3
MAX_PAGE_BYTES = 512_000
MAX_PAGE_TEXT = 4_000
PAGE_TIMEOUT = 5
SEARCH_TIMEOUT = 10
MAX_REDIRECTS = 2
_BLOCK_TAGS = {
    "article",
    "blockquote",
    "br",
    "div",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "p",
    "section",
    "tr",
}
_IGNORED_TAGS = {"script", "style", "noscript", "svg", "template"}
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}


class WebResearchError(RuntimeError):
    pass


class WebPageError(RuntimeError):
    pass


@dataclass(frozen=True)
class WebSource:
    title: str
    url: str
    snippet: str
    page_text: str = ""
    fetch_error: str = ""


class _PageTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._ignored_depth = 0
        self._parts: list[str] = []

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        del attrs
        if tag in _IGNORED_TAGS:
            self._ignored_depth += 1
        elif not self._ignored_depth and tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _IGNORED_TAGS and self._ignored_depth:
            self._ignored_depth -= 1
        elif not self._ignored_depth and tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._ignored_depth:
            self._parts.append(data)

    def text(self) -> str:
        content = "".join(self._parts)
        content = re.sub(r"[ \t]+\n", "\n", content)
        content = re.sub(r"\n{3,}", "\n\n", content)
        return content.strip()


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, address: str):
        self._address = address
        self._tls_context = ssl.create_default_context()
        super().__init__(host, port=443, timeout=PAGE_TIMEOUT, context=self._tls_context)

    def connect(self) -> None:
        raw_socket = socket.create_connection((self._address, self.port), self.timeout)
        self.sock = self._tls_context.wrap_socket(raw_socket, server_hostname=self.host)


def _resolve_public_addresses(host: str) -> list[str]:
    try:
        literal_address = ipaddress.ip_address(host)
    except ValueError:
        if host.lower() == "localhost" or host.lower().endswith(
            (".localhost", ".local")
        ):
            raise WebPageError("La page ne possède pas une adresse publique.")
        try:
            addresses = {
                item[4][0]
                for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            }
        except OSError as error:
            raise WebPageError("Impossible de résoudre l’adresse de la page.") from error
    else:
        addresses = {str(literal_address)}

    if not addresses or any(
        not ipaddress.ip_address(address).is_global for address in addresses
    ):
        raise WebPageError("La page ne possède pas une adresse publique.")
    return sorted(addresses)


def _validate_page_url(url: str) -> tuple[str, str, list[str]]:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as error:
        raise WebPageError("L’adresse de la page est invalide.") from error
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
    ):
        raise WebPageError("Seules les pages HTTPS publiques sont consultées.")
    host = parsed.hostname.lower().rstrip(".")
    addresses = _resolve_public_addresses(host)
    target = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
    if parsed.query:
        target += "?" + quote(parsed.query, safe="/%?:@!$&'()*+,;=-._~")
    return host, target, addresses


def _request_public_page(url: str) -> tuple[int, dict[str, str], bytes]:
    host, target, addresses = _validate_page_url(url)
    try:
        host_header = host.encode("idna").decode("ascii")
    except UnicodeError as error:
        raise WebPageError("Le nom de domaine de la page est invalide.") from error
    if ":" in host_header:
        host_header = f"[{host_header}]"

    last_error: OSError | ssl.SSLError | http.client.HTTPException | None = None
    for address in addresses:
        connection = _PinnedHTTPSConnection(host_header.strip("[]"), address)
        try:
            connection.request(
                "GET",
                target,
                headers={
                    "Accept": "text/html, application/xhtml+xml, text/plain",
                    "Accept-Encoding": "identity",
                    "Connection": "close",
                    "Host": host_header,
                    "User-Agent": "ARGOS/0.1 (local assistant; public page text only)",
                },
            )
            response = connection.getresponse()
            headers = {key.lower(): value for key, value in response.getheaders()}
            if response.status == 200:
                content_length = headers.get("content-length")
                if content_length:
                    try:
                        announced_length = int(content_length)
                    except ValueError as error:
                        raise WebPageError(
                            "La taille annoncée par la page est invalide."
                        ) from error
                    if announced_length < 0 or announced_length > MAX_PAGE_BYTES:
                        raise WebPageError(
                            "La page dépasse la limite de taille autorisée."
                        )
                body = response.read(MAX_PAGE_BYTES + 1)
                if len(body) > MAX_PAGE_BYTES:
                    raise WebPageError(
                        "La page dépasse la limite de taille autorisée."
                    )
            else:
                body = b""
            return response.status, headers, body
        except WebPageError:
            raise
        except (OSError, ssl.SSLError, http.client.HTTPException) as error:
            last_error = error
        finally:
            connection.close()
    raise WebPageError("La connexion à la page a échoué.") from last_error


def fetch_public_page(url: str) -> str:
    current_url = url
    for redirect_count in range(MAX_REDIRECTS + 1):
        status, headers, body = _request_public_page(current_url)
        if status in _REDIRECT_STATUSES:
            location = headers.get("location")
            if not location or redirect_count == MAX_REDIRECTS:
                raise WebPageError("La page redirige trop souvent ou sans destination.")
            current_url = urljoin(current_url, location)
            continue
        if status != 200:
            raise WebPageError(f"La page a répondu avec le statut HTTP {status}.")
        if headers.get("content-encoding", "identity").lower() not in ("", "identity"):
            raise WebPageError("Le format compressé de la page n’est pas pris en charge.")
        content_type = headers.get("content-type", "")
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type not in ("text/html", "application/xhtml+xml", "text/plain"):
            raise WebPageError("Le type de contenu de la page n’est pas pris en charge.")
        message = Message()
        message["content-type"] = content_type
        charset = message.get_content_charset() or "utf-8"
        try:
            page = body.decode(charset, errors="replace")
        except LookupError:
            page = body.decode("utf-8", errors="replace")
        if media_type == "text/plain":
            text = page
        else:
            parser = _PageTextParser()
            parser.feed(page)
            parser.close()
            text = parser.text()
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        if not text:
            raise WebPageError("Aucun texte lisible n’a été trouvé sur la page.")
        return text[:MAX_PAGE_TEXT]
    raise WebPageError("La page n’a pas pu être consultée.")


def _safe_result_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return False
    if (
        parsed.scheme.lower() not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 80, 443)
    ):
        return False
    host = parsed.hostname.lower().rstrip(".")
    if host == "localhost" or host.endswith((".localhost", ".local")):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return True
    return address.is_global


class WebResearch:
    def search(self, query: str) -> list[WebSource]:
        query = query.strip()
        if not query or len(query) > MAX_QUERY_LENGTH:
            raise WebResearchError(
                f"La requête Web doit contenir de 1 à {MAX_QUERY_LENGTH} caractères."
            )
        try:
            results = DDGS(timeout=SEARCH_TIMEOUT).text(
                query,
                region="fr-fr",
                safesearch="moderate",
                max_results=MAX_RESULTS,
                backend="auto",
            )
        except DDGSException as error:
            LOGGER.warning("Web search failed: %s", type(error).__name__)
            raise WebResearchError(
                "La recherche Web est indisponible ou temporairement limitée. "
                "Réessaie plus tard."
            ) from error

        sources: list[WebSource] = []
        seen_urls: set[str] = set()
        for result in results[:MAX_RESULTS]:
            if not isinstance(result, dict):
                continue
            title = result.get("title")
            url = result.get("href")
            snippet = result.get("body")
            if (
                not isinstance(title, str)
                or not isinstance(url, str)
                or not isinstance(snippet, str)
            ):
                continue
            title = title[:260].strip()
            url = url.strip()
            if (
                not title
                or len(url) > 2048
                or not _safe_result_url(url)
                or url in seen_urls
            ):
                continue
            seen_urls.add(url)
            sources.append(WebSource(title, url, snippet[:1100].strip()[:1000]))

        if not sources:
            raise WebResearchError(
                "Aucun résultat Web exploitable n’a été trouvé pour cette requête."
            )

        enriched_sources: list[WebSource] = []
        pages_read = 0
        for source in sources:
            if pages_read >= MAX_PAGES:
                enriched_sources.append(source)
                continue
            if not source.url.lower().startswith("https://"):
                enriched_sources.append(
                    WebSource(
                        source.title,
                        source.url,
                        source.snippet,
                        fetch_error="La page n’utilise pas HTTPS.",
                    )
                )
                continue
            pages_read += 1
            try:
                page_text = fetch_public_page(source.url)
            except WebPageError as error:
                LOGGER.info(
                    "Web page text unavailable for %s: %s",
                    urlsplit(source.url).hostname,
                    error,
                )
                enriched_sources.append(
                    WebSource(
                        source.title,
                        source.url,
                        source.snippet,
                        fetch_error=str(error),
                    )
                )
            else:
                enriched_sources.append(
                    WebSource(source.title, source.url, source.snippet, page_text)
                )
        return enriched_sources
