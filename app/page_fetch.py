"""Anonymous, pinned-IP HTTPS page retrieval; no redirects, cookies or proxy."""

import asyncio
import ipaddress
import re
import socket
import ssl
import weakref
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlsplit, urlunsplit

import certifi
import httpcore
from fastapi import HTTPException

AGENT = "KnowlyPageReader"
MAX_BODY = 256 * 1024
MAX_ROBOTS = 64 * 1024
MAX_TEXT = 8000
RESTRICTED = {"nosnippet", "noai", "noarchive", "noindex", "none"}
_slots = weakref.WeakKeyDictionary()


def blocked(code="PAGE_UNAVAILABLE", status=422):
    return HTTPException(status, {"code": code})


def normalized_url(value):
    if not isinstance(value, str) or not value or len(value) > 240 or "\\" in value:
        raise blocked("PAGE_URL_INVALID")
    if any(ord(c) < 33 or ord(c) == 127 for c in value):
        raise blocked("PAGE_URL_INVALID")
    try:
        url = urlsplit(value)
        host = (url.hostname or "").encode("idna").decode("ascii").lower()
        if (
            url.scheme.lower() != "https"
            or url.username is not None
            or url.password is not None
            or url.port not in (None, 443)
            or url.query
            or url.fragment
            or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host)
            or re.fullmatch(r"[0-9.]+", host)
            or host.endswith((".local", ".localhost", ".internal", ".test"))
        ):
            raise ValueError()
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError()
        path = url.path or "/"
        if re.search(r"%(?:2f|5c|3f|23|25|0[0-9a-f]|1[0-9a-f]|7f)", path, re.I):
            raise ValueError()
        if re.search(r"%(?![0-9a-fA-F]{2})", path):
            raise ValueError()
        path = unquote(path, encoding="utf-8", errors="strict")
        if any(part in (".", "..") for part in path.split("/")):
            raise ValueError()
        if any(ord(c) < 32 or ord(c) == 127 or c == "\\" for c in path):
            raise ValueError()
        canonical = urlunsplit(("https", host, quote(path, safe="/-._~"), "", ""))
        if len(canonical) > 240:
            raise ValueError()
        return canonical, host, path
    except (UnicodeError, ValueError):
        raise blocked("PAGE_URL_INVALID") from None


def public_address(value):
    try:
        if "%" in value:
            return False
        ip = ipaddress.ip_address(value)
        if not ip.is_global or ip.is_multicast or ip.is_unspecified:
            return False
        if isinstance(ip, ipaddress.IPv4Address) and any(
            ip in ipaddress.ip_network(network)
            for network in ("192.0.0.0/24", "192.88.99.0/24", "198.18.0.0/15", "240.0.0.0/4")
        ):
            return False
        if isinstance(ip, ipaddress.IPv6Address):
            # Exclude mapped, transition and tunnel ranges even if their outer
            # address looks global; a gateway could route the embedded IP.
            if (
                ip.ipv4_mapped
                or ip.sixtofour
                or ip.teredo
                or ip not in ipaddress.ip_network("2000::/3")
            ):
                return False
        return True
    except ValueError:
        return False


async def resolve(host):
    try:
        answers = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM), timeout=4
        )
    except (OSError, TimeoutError):
        raise blocked("PAGE_DNS_UNAVAILABLE", 502) from None
    addresses = sorted(
        {item[4][0] for item in answers if item[0] in (socket.AF_INET, socket.AF_INET6)}
    )
    if not addresses or len(addresses) > 16 or any(not public_address(ip) for ip in addresses):
        raise blocked("PAGE_ADDRESS_FORBIDDEN")
    return addresses[0]


class PinnedBackend(httpcore.AsyncNetworkBackend):
    def __init__(self, hostname, address, backend=None):
        self.hostname, self.address = hostname, address
        self.backend = backend or httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        if host != self.hostname or port != 443 or not public_address(self.address):
            raise blocked("PAGE_ADDRESS_FORBIDDEN")
        return await self.backend.connect_tcp(
            self.address, 443, timeout=timeout, local_address=None, socket_options=socket_options
        )

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise blocked("PAGE_ADDRESS_FORBIDDEN")

    async def sleep(self, seconds):
        await self.backend.sleep(seconds)


def robots_allowed(raw, path):
    try:
        text = raw.decode("utf-8-sig", errors="strict")
    except UnicodeError:
        return False
    groups, agents, rules, seen_rules = [], [], [], False
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        name, value = (part.strip() for part in line.split(":", 1))
        name = name.lower()
        if name == "user-agent":
            if seen_rules:
                groups.append((agents, rules))
                agents, rules, seen_rules = [], [], False
            agents.append(value.lower())
        elif name in ("allow", "disallow", "crawl-delay") and agents:
            seen_rules = True
            if name == "crawl-delay" and value not in ("0", "0.0", ""):
                rules.append(("deny_all", "/"))
            elif value and name in ("allow", "disallow"):
                rules.append((name, value))
    if agents:
        groups.append((agents, rules))
    matched = []
    for names, group_rules in groups:
        for name in names:
            if name == "*" or (name and name in AGENT.lower()):
                matched.append((0 if name == "*" else len(name), group_rules))
    if not matched:
        return True
    best = max(score for score, _ in matched)
    applicable = [rule for score, group in matched if score == best for rule in group]
    if len(applicable) > 1000:
        return False
    matches = []
    for kind, pattern in applicable:
        if (
            kind == "deny_all"
            or "%" in pattern
            or len(pattern) > 1000
            or any(ord(c) < 32 for c in pattern)
        ):
            return False
        anchored = pattern.endswith("$")
        pattern = pattern[:-1] if anchored else pattern
        parts = pattern.split("*")
        matched_path = path.startswith(parts[0])
        cursor = len(parts[0])
        for index, part in enumerate(parts[1:], start=1):
            if not matched_path:
                break
            if anchored and index == len(parts) - 1:
                offset = len(path) - len(part)
                matched_path = offset >= cursor and path.endswith(part)
            else:
                offset = path.find(part, cursor)
                matched_path = offset >= 0
            cursor = offset + len(part)
        if anchored and len(parts) == 1:
            matched_path = path == parts[0]
        if matched_path:
            matches.append((len(pattern.replace("*", "").encode("utf-8")), kind == "allow"))
    return max(matches)[1] if matches else True


class Extractor(HTMLParser):
    SKIP = {
        "script",
        "style",
        "noscript",
        "template",
        "svg",
        "iframe",
        "form",
        "nav",
        "footer",
        "header",
        "aside",
        "head",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.parts, self.title = [], [], []
        self.restricted = False
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and (attrs.get("name") or "").lower() in ("robots", AGENT.lower()):
            self.restricted |= restrictions(attrs.get("content", ""))
        self.in_title = tag == "title" or self.in_title
        style = re.sub(r"\s+", "", (attrs.get("style") or "").lower())
        hidden = (
            tag in self.SKIP
            or "data-nosnippet" in attrs
            or "hidden" in attrs
            or (attrs.get("aria-hidden") or "").lower() == "true"
            or "display:none" in style
            or "visibility:hidden" in style
        )
        if tag not in {
            "meta",
            "link",
            "img",
            "br",
            "hr",
            "input",
            "source",
            "area",
            "base",
            "embed",
            "param",
            "track",
            "wbr",
        }:
            if len(self.stack) >= 128:
                raise blocked("PAGE_FORMAT_INVALID")
            self.stack.append((tag, hidden or bool(self.stack and self.stack[-1][1])))

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        elif not self.stack or not self.stack[-1][1]:
            self.parts.append(data)


def restrictions(value):
    value = (value or "").lower()
    return "max-snippet" in value or bool(RESTRICTED.intersection(re.findall(r"[a-z]+", value)))


def text_from_html(body, content_type, robots_header):
    if restrictions(robots_header):
        raise blocked("PAGE_SITE_RESTRICTED")
    try:
        text = body.decode("utf-8-sig", errors="strict")
    except UnicodeError:
        raise blocked("PAGE_ENCODING_UNSUPPORTED") from None
    title = ""
    if content_type == "text/html":
        parser = Extractor()
        try:
            parser.feed(text)
            parser.close()
        except (ValueError, RecursionError):
            raise blocked("PAGE_FORMAT_INVALID") from None
        if parser.restricted:
            raise blocked("PAGE_SITE_RESTRICTED")
        title = " ".join(" ".join(parser.title).split())[:120]
        text = " ".join(" ".join(parser.parts).split())
    else:
        text = " ".join(text.split())
    if not text:
        raise blocked("PAGE_NO_TEXT")
    return {"title": title, "text": text[:MAX_TEXT], "partial": len(text) > MAX_TEXT}


async def read_response(response, limit):
    headers = {}
    for name, value in response.headers:
        key = name.decode("ascii", errors="ignore").lower()
        headers.setdefault(key, []).append(value.decode("latin1"))
    if any(
        len(headers.get(key, [])) > 1
        for key in ("content-length", "content-encoding", "content-type")
    ):
        raise blocked("PAGE_FORMAT_INVALID")
    if headers.get("content-encoding", ["identity"])[0].strip().lower() not in ("", "identity"):
        raise blocked("PAGE_ENCODING_UNSUPPORTED")
    length = headers.get("content-length", [""])[0]
    if length and (
        not length.isascii() or not length.isdigit() or len(length) > 10 or int(length) > limit
    ):
        raise blocked("PAGE_TOO_LARGE", 413)
    data = bytearray()
    async for chunk in response.aiter_stream():
        if len(data) + len(chunk) > limit:
            raise blocked("PAGE_TOO_LARGE", 413)
        data.extend(chunk)
    return bytes(data), headers


async def fetch(value, before_request):
    loop = asyncio.get_running_loop()
    slots = _slots.setdefault(loop, asyncio.Semaphore(4))
    try:
        await asyncio.wait_for(slots.acquire(), timeout=1)
    except TimeoutError:
        raise blocked("PAGE_BUSY", 503) from None
    try:
        return await _fetch(value, before_request)
    finally:
        slots.release()


async def _fetch(value, before_request):
    url, host, path = normalized_url(value)
    try:
        async with asyncio.timeout(20):
            await before_request()
            address = await resolve(host)
            context = ssl.create_default_context(cafile=certifi.where())
            async with httpcore.AsyncConnectionPool(
                ssl_context=context,
                network_backend=PinnedBackend(host, address),
                max_connections=1,
                max_keepalive_connections=1,
                retries=0,
            ) as pool:
                headers = {
                    "Host": host,
                    "User-Agent": AGENT + "/1.0",
                    "Accept-Encoding": "identity",
                    "Accept": "text/html,text/plain;q=0.9",
                }
                extensions = {"timeout": {"connect": 5, "read": 7, "write": 5, "pool": 5}}
                await before_request()
                async with pool.stream(
                    "GET", "https://" + host + "/robots.txt", headers=headers, extensions=extensions
                ) as response:
                    if response.status == 200:
                        rules, robot_headers = await read_response(response, MAX_ROBOTS)
                        robot_type = (
                            robot_headers.get("content-type", [""])[0]
                            .split(";", 1)[0]
                            .strip()
                            .lower()
                        )
                        if robot_type != "text/plain" or rules.lstrip().startswith(b"<"):
                            raise blocked("PAGE_ROBOTS_UNAVAILABLE")
                        if not robots_allowed(rules, path):
                            raise blocked("PAGE_ROBOTS_BLOCKED")
                    elif response.status not in (404, 410):
                        raise blocked("PAGE_ROBOTS_UNAVAILABLE")
                await before_request()
                async with pool.stream(
                    "GET", url, headers=headers, extensions=extensions
                ) as response:
                    if response.status != 200:
                        raise blocked("PAGE_HTTP_UNAVAILABLE", 502)
                    body, meta = await read_response(response, MAX_BODY)
            from email.message import Message

            header = Message()
            raw_type = meta.get("content-type", [""])[0]
            if not raw_type:
                raise blocked("PAGE_TYPE_UNSUPPORTED")
            header["Content-Type"] = raw_type
            content_type = header.get_content_type().lower()
            charset = header.get_content_charset()
            if charset and charset.lower().replace("_", "-") not in ("utf-8", "utf8"):
                raise blocked("PAGE_ENCODING_UNSUPPORTED")
            if content_type not in ("text/html", "text/plain"):
                raise blocked("PAGE_TYPE_UNSUPPORTED")
            result = text_from_html(body, content_type, " ".join(meta.get("x-robots-tag", [])))
            return {"url": url, **result}
    except (
        httpcore.NetworkError,
        httpcore.TimeoutException,
        httpcore.ProtocolError,
        TimeoutError,
        OSError,
    ):
        raise blocked("PAGE_NETWORK_UNAVAILABLE", 502) from None
