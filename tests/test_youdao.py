import hashlib
import unittest
from urllib.parse import parse_qs

import httpx

from floatisle.services import youdao


CREDS = youdao.Credentials("appid123", "secret456")


def _expected_sign(app_key, secret, text, salt, curtime):
    n = len(text)
    inp = text if n <= 20 else text[:10] + str(n) + text[-10:]
    return hashlib.sha256((app_key + inp + salt + curtime + secret).encode("utf-8")).hexdigest()


class SignatureTests(unittest.TestCase):
    def test_short_text_uses_whole_string(self):
        got = youdao.sign("k", "s", "こんにちは", "salt", "123")
        self.assertEqual(got, _expected_sign("k", "s", "こんにちは", "salt", "123"))

    def test_long_text_uses_truncated_form(self):
        text = "あ" * 30
        got = youdao.sign("k", "s", text, "salt", "123")
        self.assertEqual(got, _expected_sign("k", "s", text, "salt", "123"))
        self.assertNotEqual(got, hashlib.sha256(("k" + text + "salt123s").encode()).hexdigest())

    def test_auth_fields_are_unique_per_call(self):
        a = youdao._auth(CREDS, "テスト")
        b = youdao._auth(CREDS, "テスト")
        self.assertNotEqual(a["salt"], b["salt"])       # 重复 salt 会被判 207 重放
        self.assertEqual(a["signType"], "v3")
        self.assertEqual(len(a["sign"]), 64)


class ChunkTests(unittest.TestCase):
    def test_short_text_stays_whole(self):
        self.assertEqual(youdao.split_chunks("短い文"), ["短い文"])

    def test_empty_text(self):
        self.assertEqual(youdao.split_chunks(""), [])

    def test_long_text_splits_without_losing_characters(self):
        text = "".join(f"第{i}句。" for i in range(2000))
        chunks = youdao.split_chunks(text, limit=100)
        self.assertGreater(len(chunks), 1)
        self.assertEqual("".join(chunks), text)
        self.assertTrue(all(len(c) <= 100 for c in chunks))

    def test_no_breakpoint_hard_cuts(self):
        text = "あ" * 250
        chunks = youdao.split_chunks(text, limit=100)
        self.assertEqual("".join(chunks), text)


class NmtTests(unittest.TestCase):
    def run_nmt(self, response):
        seen = []

        def handler(request):
            seen.append(request)
            return response(request) if callable(response) else response

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            return youdao.nmt("テスト", CREDS, client=client), seen

    def test_success(self):
        out, seen = self.run_nmt(httpx.Response(200, json={"errorCode": "0", "translation": ["测试"]}))
        self.assertEqual(out, "测试")
        self.assertEqual(str(seen[0].url), youdao.NMT_URL)
        self.assertIn(b"from=auto", seen[0].content)

    def test_error_code_becomes_message(self):
        with self.assertRaises(youdao.YoudaoError) as ctx:
            self.run_nmt(httpx.Response(200, json={"errorCode": "202"}))
        self.assertEqual(ctx.exception.code, "202")
        self.assertIn("签名校验失败", str(ctx.exception))

    def test_missing_credentials(self):
        with self.assertRaises(youdao.YoudaoError):
            youdao.nmt("テスト", youdao.Credentials("", ""))

    def test_long_text_is_chunked(self):
        sizes = []

        def respond(request):
            q = parse_qs(request.content.decode("utf-8"))["q"][0]
            sizes.append(len(q))
            self.assertLessEqual(len(q), youdao.NMT_CHUNK)   # 单次查询上限 5000
            return httpx.Response(200, json={"errorCode": "0", "translation": ["片"]})

        text = "あ" * 6000
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            out = youdao.nmt(text, CREDS, client=client)
        self.assertEqual(out, "片片")
        self.assertEqual(sum(sizes), 6000)                   # 一块不多一块不少


class LlmTests(unittest.TestCase):
    def stream_lines(self, payloads):
        body = "".join(f"data: {p}\n\n" for p in payloads)
        return httpx.Response(200, text=body, headers={"Content-Type": "text/event-stream"})

    def test_incremental_stream_is_joined(self):
        body = self.stream_lines(['{"code":"0","successful":true,"data":{"transIncre":"你"}}',
                                  '{"code":"0","successful":true,"data":{"transIncre":"好"}}'])
        pieces = []
        with httpx.Client(transport=httpx.MockTransport(lambda r: body)) as client:
            out = youdao.llm("テスト", CREDS, client=client, on_delta=pieces.append)
        self.assertEqual(out, "你好")
        self.assertEqual(pieces, ["你", "好"])

    def test_full_stream_replaces_accumulated(self):
        body = self.stream_lines(['{"code":"0","successful":true,"data":{"transFull":"甲"}}',
                                  '{"code":"0","successful":true,"data":{"transFull":"甲乙"}}'])
        with httpx.Client(transport=httpx.MockTransport(lambda r: body)) as client:
            out = youdao.llm("テスト", CREDS, client=client)
        self.assertEqual(out, "甲乙")

    def test_error_frame_raises(self):
        body = self.stream_lines(['{"code":"110","successful":false,"message":"no permission"}'])
        with httpx.Client(transport=httpx.MockTransport(lambda r: body)) as client:
            with self.assertRaises(youdao.YoudaoError) as ctx:
                youdao.llm("テスト", CREDS, client=client)
        self.assertEqual(ctx.exception.code, "110")

    def test_checkpoint_stops_stream(self):
        class Stop(Exception):
            pass

        def boom():
            raise Stop()

        body = self.stream_lines(['{"code":"0","successful":true,"data":{"transIncre":"x"}}'])
        with httpx.Client(transport=httpx.MockTransport(lambda r: body)) as client:
            with self.assertRaises(Stop):
                youdao.llm("テスト", CREDS, client=client, checkpoint=boom)


class ProviderSwitchTests(unittest.TestCase):
    """翻译页的服务开关读 config.json → translate.provider。"""

    def setUp(self):
        from floatisle.core import config as config_mod
        self.cfg = config_mod.cfg
        self.saved = {"provider": self.cfg.get("translate.provider"),
                      "key": self.cfg.get("translate.youdao.app_key"),
                      "secret": self.cfg.get("translate.youdao.app_secret"),
                      "deepseek": self.cfg.get("translate.api_key")}

    def tearDown(self):
        self.cfg.set("translate.provider", self.saved["provider"], save=False)
        self.cfg.set("translate.youdao.app_key", self.saved["key"], save=False)
        self.cfg.set("translate.youdao.app_secret", self.saved["secret"], save=False)
        self.cfg.set("translate.api_key", self.saved["deepseek"], save=False)

    def test_defaults_to_deepseek(self):
        from floatisle.services import translate as svc
        self.cfg.set("translate.provider", "bogus", save=False)
        self.assertEqual(svc.provider(), "deepseek")     # 未知值不会被当成有道

    def test_youdao_selected(self):
        from floatisle.services import translate as svc
        self.cfg.set("translate.provider", "youdao", save=False)
        self.assertEqual(svc.provider(), "youdao")

    def test_has_key_follows_provider(self):
        from floatisle.services import translate as svc
        self.cfg.set("translate.provider", "youdao", save=False)
        self.cfg.set("translate.youdao.app_key", "", save=False)
        self.cfg.set("translate.youdao.app_secret", "", save=False)
        self.assertFalse(svc.youdao_creds().ok())
        self.cfg.set("translate.youdao.app_key", "k", save=False)
        self.cfg.set("translate.youdao.app_secret", "s", save=False)
        self.assertTrue(svc.youdao_creds().ok())

    def test_balance_text_reports_missing_credentials(self):
        text = youdao.balance_text(youdao.Credentials("", ""))
        self.assertIn("translate.youdao", text)


class TranslateServiceTests(unittest.TestCase):
    """翻译页服务层的路由：provider=youdao 时不该再去碰 DeepSeek 的接口。"""

    @classmethod
    def setUpClass(cls):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6 import QtCore
        cls.app = QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])

    def setUp(self):
        from floatisle.core import config as config_mod
        self.cfg = config_mod.cfg
        self.saved = {"provider": self.cfg.get("translate.provider"),
                      "mode": self.cfg.get("translate.youdao.mode"),
                      "key": self.cfg.get("translate.youdao.app_key"),
                      "secret": self.cfg.get("translate.youdao.app_secret"),
                      "deepseek": self.cfg.get("translate.api_key")}
        self.cfg.set("translate.provider", "youdao", save=False)
        self.cfg.set("translate.youdao.app_key", "K", save=False)
        self.cfg.set("translate.youdao.app_secret", "S", save=False)

    def tearDown(self):
        for k, v in self.saved.items():
            if k == "provider":
                self.cfg.set("translate.provider", v, save=False)
            elif k == "mode":
                self.cfg.set("translate.youdao.mode", v, save=False)
            elif k == "key":
                self.cfg.set("translate.youdao.app_key", v, save=False)
            elif k == "secret":
                self.cfg.set("translate.youdao.app_secret", v, save=False)
            else:
                self.cfg.set("translate.api_key", v, save=False)

    def _service(self):
        from floatisle.services.translate import TranslateService
        return TranslateService()

    def test_nmt_mode_reaches_finished(self):
        from unittest.mock import patch
        svc = self._service()
        got = []
        svc.finished.connect(lambda rid, text: got.append(text))
        self.cfg.set("translate.youdao.mode", "nmt", save=False)
        with patch("floatisle.services.youdao.nmt", return_value="译文") as nmt:
            svc._current = 1
            svc._work(1, "テスト")
        self.assertEqual(got, ["译文"])
        self.assertEqual(nmt.call_args.args[0], "テスト")

    def test_llm_mode_streams_deltas(self):
        from unittest.mock import patch

        def fake_llm(text, creds, on_delta=None, **kw):
            on_delta("译")
            on_delta("文")
            return "译文"

        svc = self._service()
        pieces, done = [], []
        svc.delta.connect(lambda rid, piece: pieces.append(piece))
        svc.finished.connect(lambda rid, text: done.append(text))
        self.cfg.set("translate.youdao.mode", "llm", save=False)
        with patch("floatisle.services.youdao.llm", side_effect=fake_llm):
            svc._current = 1
            svc._work(1, "テスト")
        self.assertEqual(pieces, ["译", "文"])
        self.assertEqual(done, ["译文"])

    def test_missing_credentials_fails_with_hint(self):
        from unittest.mock import patch
        self.cfg.set("translate.youdao.app_key", "", save=False)
        self.cfg.set("translate.youdao.app_secret", "", save=False)
        svc = self._service()
        errors = []
        svc.failed.connect(lambda rid, msg: errors.append(msg))
        with patch("floatisle.services.youdao.nmt") as nmt:
            svc._current = 1
            svc._work(1, "テスト")
        self.assertFalse(nmt.called)                 # 没凭据就不该发请求
        self.assertEqual(len(errors), 1)
        self.assertIn("translate.youdao", errors[0])

    def test_youdao_error_is_friendly(self):
        from unittest.mock import patch
        svc = self._service()
        errors = []
        svc.failed.connect(lambda rid, msg: errors.append(msg))
        self.cfg.set("translate.youdao.mode", "nmt", save=False)
        with patch("floatisle.services.youdao.nmt",
                   side_effect=youdao.YoudaoError("202")):
            svc._current = 1
            svc._work(1, "テスト")
        self.assertIn("签名校验失败", errors[0])


if __name__ == "__main__":
    unittest.main()
