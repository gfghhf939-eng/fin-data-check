"""桌面入口的服务、浏览器回退与重复启动。"""
import json
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import ProxyHandler, Request, build_opener

from fin_data_check.desktop import instance, open_page, running_server


class DesktopTests(unittest.TestCase):
    def test_server_ready_and_cleanup_even_when_launcher_fails(self):
        client = build_opener(ProxyHandler({}))
        with self.assertRaisesRegex(RuntimeError, "close"):
            with running_server() as server:
                host, port = server.server_address
                self.assertEqual(host, "127.0.0.1")
                self.assertGreater(port, 0)
                origin = f"http://{host}:{port}"
                with client.open(origin + "/", timeout=5) as r:
                    self.assertIn("数据校验工作台", r.read().decode())
                headers = {"Origin": origin, "X-FDC": "1", "Content-Type": "application/json"}
                req = Request(origin + "/api/demo", b"{}", headers)
                with client.open(req, timeout=5) as r:
                    token = json.load(r)["id"]
                folder = Path(server.databases[token][0].name)
                self.assertTrue((folder / "data.db").exists())
                raise RuntimeError("close")
        self.assertFalse(folder.exists())
        self.assertFalse(server.databases)
        with socket.socket() as s:
            s.settimeout(1)
            self.assertNotEqual(s.connect_ex((host, port)), 0)

    def test_server_selects_free_port(self):
        with running_server() as a, running_server() as b:
            self.assertNotEqual(a.server_port, b.server_port)

    def test_browser_unavailable_is_recoverable(self):
        url = "http://127.0.0.1:45678/"
        with patch("fin_data_check.desktop.webbrowser.open", side_effect=[False, OSError("no app"), True]) as op:
            self.assertFalse(open_page(url))
            self.assertFalse(open_page(url))
            self.assertTrue(open_page(url))
            op.assert_called_with(url)

    @unittest.skipUnless(os.name == "nt", "Windows 桌面版")
    def test_repeat_launch_notifies_original_then_releases(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp, "测试 空格", "fin-data-check.exe")
            with instance(binary) as first:
                self.assertIsNotNone(first)
                self.assertFalse(first())
                with instance(binary) as second:
                    self.assertIsNone(second)
                self.assertTrue(first())
                self.assertFalse(first())
                with instance(Path(tmp, "other.exe")) as other:
                    self.assertIsNotNone(other)
            with instance(binary) as again:
                self.assertIsNotNone(again)
                self.assertFalse(again())
