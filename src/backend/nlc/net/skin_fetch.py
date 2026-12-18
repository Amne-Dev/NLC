"""Fetch public Minecraft skins without letting a URL select a file or private host."""

import base64
import io
import ipaddress
import json
import re
import socket
import ssl
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlsplit

import certifi
import urllib3
from PIL import Image, ImageOps

MAX_BYTES = 5 * 1024 * 1024
TIMEOUT = "Skin service timed out. Try again."
INVALID = "Enter a Minecraft username, UUID or public HTTPS skin URL."
BAD_IMAGE = "This image is not a valid 64×64 or 64×32 Minecraft PNG."
_workers = ThreadPoolExecutor(3, thread_name_prefix="skin-fetch")


class SkinError(ValueError):
    pass


def parse_input(text):
    text = text.strip()
    if re.fullmatch(r"[A-Za-z0-9_]{1,16}", text):
        return "name", text
    if re.fullmatch(
        r"(?i)(?:[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})", text
    ):
        return "uuid", uuid.UUID(text).hex
    return "url", checked_url(text).geturl()


def checked_url(text):
    if len(text) > 4096 or re.search(r"[\x00-\x20\\\x7f]", text):
        raise SkinError(INVALID)
    try:
        u = urlsplit(text)
        host = u.hostname
        if not host or u.username is not None or "%" in host:
            raise SkinError(INVALID)
        if (
            u.scheme == "http"
            and host == "textures.minecraft.net"
            and u.port in (None, 80)
        ):
            u = u._replace(scheme="https", netloc=host)
        if u.scheme != "https" or u.port not in (None, 443):
            raise SkinError(INVALID)
        return u._replace(fragment="")
    except ValueError:
        raise SkinError(INVALID) from None


def public_ips(host):
    addresses = list(
        dict.fromkeys(
            x[4][0] for x in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        )
    )
    for value in addresses:
        ip = ipaddress.ip_address(value)
        if (
            not ip.is_global
            or ip.is_multicast
            or ip.is_reserved
            or getattr(ip, "ipv4_mapped", None)
        ):
            raise SkinError("Skin URLs must point to a public HTTPS server.")
    return addresses


def remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise SkinError(TIMEOUT)
    return min(seconds, 6)


def fetch(url, deadline, limit=MAX_BYTES):
    context = ssl.create_default_context()
    context.load_verify_locations(certifi.where())
    for _ in range(5):
        u = checked_url(url)
        host = u.hostname.encode("idna").decode("ascii")
        addresses = public_ips(host)
        redirected = False
        for ip in addresses[:4]:
            # Connect to the validated IP while verifying the original hostname.
            pool = urllib3.HTTPSConnectionPool(
                ip, 443, ssl_context=context, server_hostname=host, assert_hostname=host
            )
            try:
                target = u.path or "/"
                if u.query:
                    target += "?" + u.query
                response = pool.urlopen(
                    "GET",
                    target,
                    headers={
                        "Host": f"[{host}]" if ":" in host else host,
                        "User-Agent": "Ny-Luna/4.2",
                        "Accept-Encoding": "identity",
                    },
                    timeout=remaining(deadline),
                    retries=False,
                    redirect=False,
                    preload_content=False,
                )
                try:
                    if response.status in (301, 302, 303, 307, 308):
                        url = urljoin(url, response.headers.get("Location", ""))
                        redirected = True
                        break
                    if response.status == 429:
                        raise SkinError("Too many requests. Try again later.")
                    if response.status in (204, 404):
                        raise SkinError("Player or skin not found.")
                    if response.status != 200:
                        raise SkinError(
                            f"Skin service returned HTTP {response.status}."
                        )
                    data = bytearray()
                    for chunk in response.stream(32768, decode_content=False):
                        remaining(deadline)
                        data.extend(chunk)
                        if len(data) > limit:
                            raise SkinError("Skin response exceeds the size limit.")
                    return bytes(data)
                finally:
                    response.close()
            except (ssl.SSLError, urllib3.exceptions.SSLError):
                raise SkinError(
                    "Secure connection failed. Check certificates and system time."
                ) from None
            except (TimeoutError, urllib3.exceptions.TimeoutError):
                if ip == addresses[:4][-1]:
                    raise SkinError(TIMEOUT) from None
            except (OSError, urllib3.exceptions.HTTPError):
                continue
            finally:
                pool.close()
        if not redirected:
            raise SkinError("Cannot connect to the skin service.")
    raise SkinError("Too many skin URL redirects.")


def normalize(raw):
    try:
        with Image.open(io.BytesIO(raw), formats=["PNG"]) as img:
            if img.size not in ((64, 32), (64, 64)) or img.is_animated:
                raise SkinError(BAD_IMAGE)
            img.verify()
        with Image.open(io.BytesIO(raw)) as src:
            skin = src.convert("RGBA")
        legacy = skin.height == 32
        if legacy:
            # Reverse the individual limb faces and swap left/right side faces.
            expanded = Image.new("RGBA", (64, 64))
            expanded.paste(skin, (0, 0))
            for start, dest in ((0, 16), (40, 32)):
                for x, y, w, h, to in (
                    (4, 16, 4, 4, 4),
                    (8, 16, 4, 4, 8),
                    (0, 20, 4, 12, 8),
                    (4, 20, 4, 12, 4),
                    (8, 20, 4, 12, 0),
                    (12, 20, 4, 12, 12),
                ):
                    expanded.paste(
                        ImageOps.mirror(
                            skin.crop((start + x, y, start + x + w, y + h))
                        ),
                        (dest + to, y + 32),
                    )
            skin = expanded
        out = io.BytesIO()
        skin.save(out, "PNG")
        return out.getvalue(), legacy
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
        raise SkinError(BAD_IMAGE) from None


def resolve(text, deadline):
    kind, value = parse_input(text)
    model = None
    if kind == "url":
        raw = fetch(value, deadline)
        label = "Imported skin"
    else:
        label = value
        try:
            uid = value
            if kind == "name":
                profile = json.loads(
                    fetch(
                        f"https://api.mojang.com/users/profiles/minecraft/{value}",
                        deadline,
                        262144,
                    )
                )
                uid = uuid.UUID(profile["id"]).hex
            session = json.loads(
                fetch(
                    f"https://sessionserver.mojang.com/session/minecraft/profile/{uid}",
                    deadline,
                    262144,
                )
            )
            label = session.get("name", value)
            blob = next(
                item["value"]
                for item in session["properties"]
                if item["name"] == "textures"
            )
            skin = json.loads(base64.b64decode(blob))["textures"]["SKIN"]
            url = checked_url(skin["url"])
            if url.hostname != "textures.minecraft.net":
                raise SkinError(INVALID)
            raw = fetch(url.geturl(), deadline)
            model = skin.get("metadata", {}).get("model")
        except (
            ValueError,
            KeyError,
            StopIteration,
            TypeError,
            AttributeError,
            OSError,
        ) as primary:
            try:
                raw = fetch(f"https://minotar.net/skin/{value}", deadline)
            except (SkinError, OSError):
                if isinstance(primary, SkinError):
                    raise primary from None
                raise SkinError("Cannot retrieve this player's skin.") from None
    png, legacy = normalize(raw)
    return (
        label,
        png,
        "classic" if legacy else model if model in ("classic", "slim") else None,
    )


def retrieve(text):
    future = _workers.submit(resolve, text, time.monotonic() + 32)
    try:
        return future.result(timeout=33)
    except TimeoutError:
        future.cancel()
        raise SkinError(TIMEOUT) from None
    except socket.gaierror:
        raise SkinError(
            "Skin hostname could not be resolved. Check your network."
        ) from None
