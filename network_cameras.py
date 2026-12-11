"""Temukan kamera di LAN lewat ONVIF dan DNS-SD, lalu ambil URL video ONVIF."""
import asyncio
import base64
import hashlib
import os
import select
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timezone
from ipaddress import IPv4Interface, IPv4Address
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urlsplit, urlunsplit
from urllib.request import HTTPDigestAuthHandler, HTTPPasswordMgrWithDefaultRealm
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4
from xml.etree.ElementTree import Element, ParseError, SubElement, tostring

import psutil
from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException
from zeroconf import IPVersion, ServiceStateChange
from zeroconf.asyncio import AsyncServiceBrowser, AsyncZeroconf


SOAP = "http://www.w3.org/2003/05/soap-envelope"
ADDRESS = "http://schemas.xmlsoap.org/ws/2004/08/addressing"
DISCOVERY = "http://schemas.xmlsoap.org/ws/2005/04/discovery"
NETWORK = "http://www.onvif.org/ver10/network/wsdl"
DEVICE = "http://www.onvif.org/ver10/device/wsdl"
MEDIA = "http://www.onvif.org/ver10/media/wsdl"
MEDIA2 = "http://www.onvif.org/ver20/media/wsdl"
SCHEMA = "http://www.onvif.org/ver10/schema"
WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
WSSE_PROFILE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-"
SERVICES = {"_rtsp._tcp.local.": "rtsp", "_rtsps._tcp.local.": "rtsps", "_mjpeg._tcp.local.": "http"}
MAX_DEVICES = 32


class NetworkCameraError(ValueError):
    pass


@dataclass(frozen=True)
class NetworkDevice:
    name: str
    host: str
    kind: str
    url: str


def ipv4_interfaces():
    active = psutil.net_if_stats()
    interfaces = {}
    for name, addresses in psutil.net_if_addrs().items():
        if name not in active or not active[name].isup:
            continue
        for address in addresses:
            if address.family == socket.AF_INET and address.netmask:
                interface = IPv4Interface((address.address, address.netmask))
                if not (interface.ip.is_loopback or interface.ip.is_link_local):
                    interfaces[interface.ip] = interface
    return list(interfaces.values())


def _put(parent, namespace, name, text=None, **attributes):
    element = SubElement(parent, f"{{{namespace}}}{name}", attributes)
    element.text = text
    return element


def _name(value, default):
    clean = " ".join(value.split()).replace(" [", " (").strip()[:50]
    return clean or default


def _xml(data):
    return fromstring(data, forbid_dtd=True)


def _same_device_url(url, host, schemes):
    """Untuk sambungan otomatis, batasi URL ke host perangkat yang ditemukan."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
        valid = (len(url) <= 1024 and parts.scheme in schemes and parts.hostname == host and
                 port != 0 and not parts.fragment and not (parts.username or parts.password) and
                 not any(char.isspace() for char in url.strip()))
    except ValueError:
        valid = False
    if not valid:
        raise NetworkCameraError("Perangkat memberi alamat video yang berbeda. Gunakan URL stream manual.")
    return parts


def _probe(message_id):
    envelope = Element(f"{{{SOAP}}}Envelope")
    header = _put(envelope, SOAP, "Header")
    _put(header, ADDRESS, "Action", DISCOVERY + "/Probe")
    _put(header, ADDRESS, "MessageID", message_id)
    _put(header, ADDRESS, "To", "urn:schemas-xmlsoap-org:ws:2005:04:discovery")
    probe = _put(_put(envelope, SOAP, "Body"), DISCOVERY, "Probe")
    _put(probe, DISCOVERY, "Types", "dn:NetworkVideoTransmitter", **{"xmlns:dn": NETWORK})
    return tostring(envelope, encoding="utf-8")


def _probe_matches(data, message_id, host):
    try:
        root = _xml(data)
    except (ParseError, DefusedXmlException):
        return []
    if root.findtext(f"./{{{SOAP}}}Header/{{{ADDRESS}}}RelatesTo") != message_id:
        return []
    devices = []
    for match in root.findall(f".//{{{DISCOVERY}}}ProbeMatch"):
        scopes = match.findtext(f"{{{DISCOVERY}}}Scopes", "").split()
        name = next((unquote(scope.split("/name/", 1)[1]) for scope in scopes
                     if scope.startswith("onvif://www.onvif.org/name/")), "")
        for endpoint in match.findtext(f"{{{DISCOVERY}}}XAddrs", "").split():
            try:
                parts = _same_device_url(endpoint, host, ("http", "https"))
            except NetworkCameraError:
                continue
            devices.append(NetworkDevice(_name(name, f"CCTV {host}"), host, "onvif", parts.geturl()))
            break
    return devices


def _discover_onvif(interfaces, duration):
    multicast = ("239.255.255.250", 3702)
    message_id = f"urn:uuid:{uuid4()}"
    probe = _probe(message_id)
    devices = {}
    with ExitStack() as stack:
        readers = {}
        for interface in interfaces:
            listener = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            try:
                listener.bind((str(interface.ip), 0))
                listener.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, interface.ip.packed)
                listener.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
                listener.sendto(probe, multicast)
            except OSError:
                continue
            readers[listener] = interface.network
        if not readers:
            raise OSError("Multicast tidak tersedia di antarmuka aktif.")
        end = time.monotonic() + duration
        while time.monotonic() < end and len(devices) < MAX_DEVICES:
            ready, _, _ = select.select(list(readers), [], [], max(0, end - time.monotonic()))
            for listener in ready:
                try:
                    data, (host, _) = listener.recvfrom(65535)
                except OSError:
                    continue
                if IPv4Address(host) not in readers[listener]:
                    continue
                for device in _probe_matches(data, message_id, host):
                    devices[device.url] = device
    return list(devices.values())[:MAX_DEVICES]


async def _discover_mdns(interfaces, duration):
    services = {}

    def announced(zeroconf, service_type, name, state_change):
        if state_change == ServiceStateChange.Removed:
            services.pop((service_type, name), None)
        elif len(services) < MAX_DEVICES:
            services[service_type, name] = None

    async with AsyncZeroconf(interfaces=[str(item.ip) for item in interfaces], ip_version=IPVersion.V4Only) as dns:
        browser = AsyncServiceBrowser(dns.zeroconf, list(SERVICES), handlers=[announced])
        try:
            await asyncio.sleep(duration)
            wanted = list(services)
            resolved = await asyncio.gather(*(dns.async_get_service_info(kind, name, timeout=900)
                                              for kind, name in wanted))
        finally:
            await browser.async_cancel()
    devices = []
    for (kind, name), info in zip(wanted, resolved):
        if info is None or not info.port:
            continue
        host = next((host for host in info.parsed_addresses(IPVersion.V4Only)
                     if any(IPv4Address(host) in item.network for item in interfaces)), None)
        if not host:
            continue
        # Hanya gunakan path yang diumumkan oleh layanan video, tanpa host lain dari TXT.
        path = (info.properties.get(b"path") or b"/").decode("utf-8", errors="replace")
        try:
            parts = urlsplit(path)
        except ValueError:
            continue
        if parts.scheme or parts.netloc or parts.fragment or not parts.path.startswith("/"):
            continue
        # Escape spasi dan Unicode tanpa mengubah parameter atau encoding yang diumumkan.
        path = quote(parts.path, safe="/:@!$&'()*+,;=%-._~")
        query = quote(parts.query, safe="=&/:+;@%?,-._~")
        url = urlunsplit((SERVICES[kind], f"{host}:{info.port}", path, query, ""))
        if len(url) <= 512:
            label = _name(name.removesuffix(f".{kind}"), f"Stream {host}")
            devices.append(NetworkDevice(label, host, "stream", url))
    return devices


def _auth_header(header, username, password):
    nonce = os.urandom(16)
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    digest = hashlib.sha1(nonce + created.encode() + password.encode()).digest()  # ONVIF PasswordDigest
    token = _put(_put(header, WSSE, "Security"), WSSE, "UsernameToken")
    _put(token, WSSE, "Username", username)
    _put(token, WSSE, "Password", base64.b64encode(digest).decode(),
         Type=WSSE_PROFILE + "username-token-profile-1.0#PasswordDigest")
    _put(token, WSSE, "Nonce", base64.b64encode(nonce).decode(),
         EncodingType=WSSE_PROFILE + "soap-message-security-1.0#Base64Binary")
    _put(token, WSU, "Created", created)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def resolve_onvif(device, username="", password=""):
    endpoint = _same_device_url(device.url, device.host, ("http", "https"))
    if password and not username:
        raise NetworkCameraError("Isi nama pengguna ONVIF bersama kata sandinya.")
    auth = HTTPPasswordMgrWithDefaultRealm()
    if username:
        auth.add_password(None, f"{endpoint.scheme}://{endpoint.netloc}/", username, password)
    client = build_opener(ProxyHandler({}), _NoRedirect(), HTTPDigestAuthHandler(auth))

    def request(url, body):
        namespace, operation = body.tag[1:].split("}", 1)
        envelope = Element(f"{{{SOAP}}}Envelope")
        if username:
            _auth_header(_put(envelope, SOAP, "Header"), username, password)
        _put(envelope, SOAP, "Body").append(body)
        action = f"{namespace}/{operation}"
        headers = {"Content-Type": f'application/soap+xml; charset=utf-8; action="{action}"'}
        try:
            with client.open(Request(url, tostring(envelope, encoding="utf-8"), headers), timeout=4) as stream:
                result = _xml(stream.read(512 * 1024))
        except HTTPError as exc:
            with exc:
                data = exc.read(8192) if exc.code == 500 else b""
            if exc.code in (401, 403) or b"NotAuthorized" in data:
                raise NetworkCameraError("ONVIF menolak akses. Periksa akun ONVIF dan waktu perangkat.") from None
            raise NetworkCameraError("Perangkat tidak menerima permintaan ONVIF ini. Gunakan URL stream manual.") from None
        except (OSError, ParseError, DefusedXmlException, ValueError):
            raise NetworkCameraError("ONVIF tidak merespons. Periksa sambungan dan layanan ONVIF pada perangkat.") from None
        if result.find(f".//{{{SOAP}}}Fault") is not None:
            raise NetworkCameraError("Perangkat tidak dapat memberi URL ONVIF. Periksa akun atau gunakan URL stream manual.")
        return result

    services = Element(f"{{{DEVICE}}}GetServices")
    _put(services, DEVICE, "IncludeCapability", "false")
    response = request(endpoint.geturl(), services)
    media = {item.findtext(f"{{{DEVICE}}}Namespace"): item.findtext(f"{{{DEVICE}}}XAddr", "")
             for item in response.findall(f".//{{{DEVICE}}}Service")}
    namespace = next((candidate for candidate in (MEDIA, MEDIA2) if media.get(candidate)), None)
    if namespace is None:
        raise NetworkCameraError("Kamera ini tidak mengumumkan layanan Media ONVIF. Gunakan URL stream manual.")
    media_url = _same_device_url(media[namespace], device.host, ("http", "https")).geturl()
    profiles = request(media_url, Element(f"{{{namespace}}}GetProfiles"))
    profile = next((item.get("token") for item in profiles.findall(f".//{{{namespace}}}Profiles")
                    if item.get("token")), None)
    if profile is None:
        raise NetworkCameraError("Tidak ada profil video ONVIF yang tersedia.")
    command = Element(f"{{{namespace}}}GetStreamUri")
    if namespace == MEDIA:
        setup = _put(command, MEDIA, "StreamSetup")
        _put(setup, SCHEMA, "Stream", "RTP-Unicast")
        _put(_put(setup, SCHEMA, "Transport"), SCHEMA, "Protocol", "RTSP")
    else:
        _put(command, MEDIA2, "Protocol", "RTSP")
    _put(command, namespace, "ProfileToken", profile)
    reply = request(media_url, command)
    url = reply.findtext(f".//{{{SCHEMA}}}Uri") or reply.findtext(f".//{{{MEDIA2}}}Uri", "")
    stream = _same_device_url(url, device.host, ("rtsp", "rtsps"))
    login = f"{quote(username, safe='')}:{quote(password, safe='')}@" if username else ""
    return urlunsplit(stream._replace(netloc=login + stream.netloc))


class NetworkCameras:
    def __init__(self):
        self.lock = threading.Lock()
        self.discovered = {}

    def scan(self):
        interfaces = ipv4_interfaces()
        if not interfaces:
            return {"devices": [], "message": "PC belum terhubung ke jaringan IPv4. Sambungkan ke Wi-Fi atau LAN."}
        if not self.lock.acquire(blocking=False):
            raise NetworkCameraError("Pemindaian masih berjalan. Coba lagi sebentar.")
        try:
            devices, failures = [], 0
            with ThreadPoolExecutor(max_workers=2) as pool:
                ws = pool.submit(_discover_onvif, interfaces, 2.8)
                dns = pool.submit(lambda: asyncio.run(_discover_mdns(interfaces, 2.8)))
                for scan in (ws, dns):
                    try:
                        devices.extend(scan.result())
                    except OSError:
                        failures += 1
            if failures == 2:
                raise NetworkCameraError("Pemindaian jaringan gagal. Periksa sambungan LAN atau gunakan URL stream.")
            now = time.monotonic()
            self.discovered = {key: value for key, value in self.discovered.items() if value[1] > now}
            results = []
            for device in sorted(set(devices), key=lambda item: (item.name.casefold(), item.host))[:MAX_DEVICES]:
                key = uuid4().hex
                if device.kind == "onvif":
                    self.discovered[key] = device, now + 300
                results.append({"id": key, "name": device.name, "host": device.host, "kind": device.kind,
                                "url": device.url if device.kind == "stream" else ""})
            message = (f"{len(results)} sumber video ditemukan." if results else
                       "Belum ada sumber video yang terdeteksi. Aktifkan ONVIF atau masukkan URL stream.")
            return {"devices": results, "message": message}
        finally:
            self.lock.release()

    def source(self, key, username, password):
        with self.lock:
            found = self.discovered.get(key)
        if found is None or found[1] < time.monotonic():
            raise NetworkCameraError("Hasil pemindaian kedaluwarsa. Pindai ulang dan pilih kamera lagi.")
        return resolve_onvif(found[0], username, password)
