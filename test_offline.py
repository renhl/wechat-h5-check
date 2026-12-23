"""Offline tests only: synthetic responses, no real accounts, network or device."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from openpyxl import load_workbook, Workbook

from verdict import BLOCKED, WARNING, OK, UNKNOWN, classify
import wechat_tester as app


class OfflineTests(unittest.TestCase):
    def test_classification(self):
        samples = [
            ("结论：停止访问\n依据：已停止访问该网页，申请恢复访问", BLOCKED),
            ("结论：正常\n依据：商品名称 选择规格 加入购物车", OK),
            ("结论：风险提示\n依据：请谨慎访问，继续访问", WARNING),
            ("结论：正常\n依据：没有出现已停止访问字样", UNKNOWN),
            ("结论：停止访问\n依据：未被微信封禁", UNKNOWN),
            ("结论：停止访问\n依据：例如：已停止访问", UNKNOWN),
            ("结论：停止访问\n依据：已停止访问，但可继续访问", UNKNOWN),
            ("结论：正常\n依据：已停止访问该网页", UNKNOWN),
            ("结论：正常\n依据：网络异常", UNKNOWN),
            ("结论：正常\n依据：文件传输助手", UNKNOWN),
            ("结论：正常\n依据：加载中", UNKNOWN),
            ("结论：正常\n依据：", UNKNOWN),
            ("未被封禁", UNKNOWN), ("", UNKNOWN), (None, UNKNOWN),
        ]
        for answer, expected in samples:
            with self.subTest(answer=answer):
                self.assertEqual(classify(answer), expected)

    @patch("wechat_tester.requests.post")
    def test_uncertain_page_never_uploaded(self, post):
        device = Mock()
        device.capture.side_effect = RuntimeError("ambiguous screen")
        with TemporaryDirectory() as folder:
            row = app.inspect_page(device, "https://example.org", Path(folder)/"demo.png", "", "")
            self.assertEqual(row[1], UNKNOWN)
            post.assert_not_called()

    @patch("wechat_tester.requests.post")
    def test_upload_and_answer(self, post):
        upload = Mock(status_code=201)
        upload.json.return_value = {"id": "file-one"}
        result = Mock(status_code=200)
        result.json.return_value = {"answer": "结论：风险提示\n依据：继续访问"}
        post.side_effect = [upload, result]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "capture.png"
            path.write_bytes(b"synthetic")
            row = app.inspect_page(Mock(), "https://example.org", path, "https://example.org/v1", "")
            self.assertEqual(row[1], WARNING)
            self.assertEqual(post.call_args.kwargs["json"]["files"][0]["upload_file_id"], "file-one")
            self.assertFalse(post.call_args.kwargs["allow_redirects"])

    @patch("wechat_tester.requests.post", side_effect=TimeoutError)
    def test_timeout_is_not_a_pass(self, post):
        with TemporaryDirectory() as folder:
            path = Path(folder)/"sample.png"
            path.write_bytes(b"synthetic")
            row = app.inspect_page(Mock(), "https://example.org", path, "", "")
            self.assertEqual(row[1], UNKNOWN)
            self.assertEqual(row[3], path.name)

    def test_input_and_report(self):
        with TemporaryDirectory() as folder:
            folder = Path(folder)
            data = folder/"pages.xlsx"
            book = Workbook()
            book.active.append(["地址"])
            book.active.append(["https://example.org/one"])
            book.save(data)
            self.assertEqual(app.read_urls(data), ["https://example.org/one"])
            book.active.append(["file:///not-an-http-link"])
            book.save(data)
            with self.assertRaises(ValueError):
                app.read_urls(data)
            app.report(folder, [["https://example.org", UNKNOWN, "=1+1 <script>", "", 0]])
            self.assertIn("&lt;script&gt;", (folder/"report.html").read_text(encoding="utf-8"))
            output = load_workbook(folder/"report.xlsx")
            self.assertEqual(output.active["C2"].data_type, "s")
            output.close()


if __name__ == "__main__":
    unittest.main()
