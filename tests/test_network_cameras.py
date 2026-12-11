"""Uji penemuan ONVIF dan resolusi stream tanpa perangkat eksternal."""
import io
import unittest
from unittest.mock import Mock, patch
from xml.etree.ElementTree import fromstring

from network_cameras import (ADDRESS, DEVICE, DISCOVERY, MEDIA, MEDIA2, SCHEMA, SOAP, WSSE,
                             NetworkCameraError, NetworkDevice, _probe_matches, resolve_onvif)


def envelope(body, header=""):
    return (f'<s:Envelope xmlns:s="{SOAP}"><s:Header>{header}</s:Header>'
            f'<s:Body>{body}</s:Body></s:Envelope>').encode()


class NetworkCameraTests(unittest.TestCase):
    def test_probe_uses_correlated_reply_and_ignores_endpoints_on_other_hosts(self):
        data = envelope(
            f'<d:ProbeMatches xmlns:d="{DISCOVERY}"><d:ProbeMatch>'
            '<d:Scopes>onvif://www.onvif.org/name/Teras%20Belakang</d:Scopes>'
            '<d:XAddrs>http://192.168.1.19/onvif http://192.168.1.20/onvif</d:XAddrs>'
            '</d:ProbeMatch></d:ProbeMatches>',
            f'<a:RelatesTo xmlns:a="{ADDRESS}">urn:uuid:test</a:RelatesTo>',
        )
        self.assertEqual(_probe_matches(data, "urn:uuid:test", "192.168.1.20"), [
            NetworkDevice("Teras Belakang", "192.168.1.20", "onvif", "http://192.168.1.20/onvif"),
        ])
        self.assertFalse(_probe_matches(data, "urn:uuid:other", "192.168.1.20"))

    def test_onvif_service_supports_both_media_versions_with_encoded_credentials(self):
        for namespace in (MEDIA, MEDIA2):
            with self.subTest(namespace=namespace):
                uri_ns = SCHEMA if namespace == MEDIA else MEDIA2
                responses = [
                    envelope(f'<GetServicesResponse xmlns="{DEVICE}"><Service>'
                             f'<Namespace>{namespace}</Namespace><XAddr>http://192.168.1.20/media</XAddr>'
                             '</Service></GetServicesResponse>'),
                    envelope(f'<GetProfilesResponse xmlns="{namespace}"><Profiles token="profile-1" />'
                             '</GetProfilesResponse>'),
                    envelope(f'<GetStreamUriResponse xmlns="{namespace}"><Uri xmlns="{uri_ns}">'
                             'rtsp://192.168.1.20:554/live</Uri></GetStreamUriResponse>'),
                ]
                client = Mock()
                client.open.side_effect = [io.BytesIO(response) for response in responses]
                device = NetworkDevice("CCTV", "192.168.1.20", "onvif", "http://192.168.1.20/onvif")
                with patch("network_cameras.build_opener", return_value=client):
                    stream = resolve_onvif(device, "camera@user", "safe:word")
                self.assertEqual(stream, "rtsp://camera%40user:safe%3Aword@192.168.1.20:554/live")
                command = fromstring(client.open.call_args.args[0].data)
                self.assertEqual(command.findtext(f".//{{{namespace}}}ProfileToken"), "profile-1")
                self.assertEqual(command.findtext(f".//{{{WSSE}}}Username"), "camera@user")
                self.assertNotIn(b"safe:word", client.open.call_args.args[0].data)

    def test_resolver_rejects_media_service_on_a_different_host(self):
        client = Mock()
        client.open.return_value = io.BytesIO(envelope(
            f'<GetServicesResponse xmlns="{DEVICE}"><Service><Namespace>{MEDIA}</Namespace>'
            '<XAddr>http://192.168.1.21/media</XAddr></Service></GetServicesResponse>',
        ))
        device = NetworkDevice("CCTV", "192.168.1.20", "onvif", "http://192.168.1.20/onvif")
        with patch("network_cameras.build_opener", return_value=client), self.assertRaises(NetworkCameraError):
            resolve_onvif(device)
        client.open.assert_called_once()
