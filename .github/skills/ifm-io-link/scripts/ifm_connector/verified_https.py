"""HTTPS device transport with optional explicit local IPv4 routing."""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import re
import socket
import ssl
import sys
import urllib.request
from pathlib import Path

from common import EXIT_SAFETY, ToolError


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _DeviceHTTPS(urllib.request.HTTPSHandler):
    def __init__(self, context, address, source, interface, pin):
        super().__init__(context=context)
        self.address, self.source, self.interface, self.pin = address, source, interface, pin

    def https_open(self, request):
        def connection(host, *, timeout, context):
            return _DeviceConnection(
                host, timeout=timeout, context=context, address=self.address,
                source=self.source, interface=self.interface, pin=self.pin,
            )
        return self.do_open(connection, request, context=self._context)


class _DeviceConnection(http.client.HTTPSConnection):
    def __init__(self, host, *, timeout, context, address, source, interface, pin):
        super().__init__(host, timeout=timeout, context=context)
        self.address, self.source, self.interface, self.pin = address, source, interface, pin

    def connect(self):
        if self.address or self.interface or self.source:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.settimeout(self.timeout)
                if self.source:
                    sock.bind((self.source, 0))
                if self.interface:
                    sock.setsockopt(socket.IPPROTO_IP, 31, socket.htonl(self.interface))
                sock.connect((self.address or self.host, self.port))
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
            except BaseException:
                sock.close()
                raise
        else:
            super().connect()
        if self.pin and hashlib.sha256(self.sock.getpeercert(binary_form=True)).hexdigest() != self.pin:
            self.close()
            raise ssl.SSLCertVerificationError("Peer leaf certificate SHA-256 differs from target pin")


def build_device_opener(*, ca_file: Path | None = None, tls_leaf_sha256: str | None = None,
                        connect_address: str | None = None, source_ip: str | None = None,
                        interface_index: int | None = None):
    for label, value in (("connect_address", connect_address), ("source_ip", source_ip)):
        if value is not None:
            try:
                ipaddress.IPv4Address(value)
            except (ValueError, TypeError) as exc:
                raise ToolError(f"{label} must be an IPv4 address", EXIT_SAFETY) from exc
            if not isinstance(value, str):
                raise ToolError(f"{label} must be a string", EXIT_SAFETY)
    if interface_index is not None and (
        sys.platform != "win32" or type(interface_index) is not int or
        not 0 < interface_index < 2**31 or not connect_address
    ):
        raise ToolError("interface_index requires Windows and an explicit connect_address", EXIT_SAFETY)
    pin = tls_leaf_sha256
    if pin is not None:
        if not isinstance(pin, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", pin) or ca_file is None:
            raise ToolError("A leaf pin requires 64 hex digits and an explicit enrolled leaf PEM", EXIT_SAFETY)
        pin = pin.lower()
        pem = ca_file.read_text(encoding="ascii").strip()
        if pem.count("-----BEGIN CERTIFICATE-----") != 1 or (
            hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest() != pin
        ):
            raise ToolError("Enrolled leaf PEM does not match configured SHA-256", EXIT_SAFETY)
    context = ssl.create_default_context(cafile=str(ca_file) if ca_file else None)
    if pin:
        context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), NoRedirect(),
        _DeviceHTTPS(context, connect_address, source_ip, interface_index, pin),
    )
    return opener, context
