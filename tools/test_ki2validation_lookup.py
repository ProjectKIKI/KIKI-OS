"""Read-only validation index filters never convert incomplete evidence into a pass."""
import unittest
from unittest.mock import Mock, patch

import ki2validation


class EvidenceTests(unittest.TestCase):
    def test_filtered_rows_require_verified_index(self):
        source = "a" * 64
        row = dict(kind="ISO", id="record", snapshot="candidate", href="/iso-build/jobs/record",
                   index_sha256=source, profile="minimal-systemd", report_sha256="c" * 64,
                   gates={"cleanup": "확인"}, error="", all_checks_verified=False)
        different = dict(row, id="wrong", index_sha256="b" * 64)
        incomplete = dict(row, id="incomplete", index_sha256="", report_sha256=None)
        with patch.object(ki2validation, "inventory", return_value={"rows":[row, different, incomplete],"pipelines":[]}):
            lib = Mock()
            html = ki2validation.page(lib, lambda _, body: body, index=source)
            self.assertIn("1건", html)
            self.assertIn("OpenStack 상태 JSON", html)
            self.assertIn("검증 미완료", html)
            self.assertNotIn("wrong", html)
            self.assertNotIn("incomplete", html)
            self.assertIn("일치하는 검증 증거가 없습니다", ki2validation.page(lib, lambda _, h: h, index="d"*64))

    def test_reject_missing_or_ambiguous_index_values(self):
        self.assertIsNone(ki2validation.index_filter({}))
        self.assertEqual(ki2validation.index_filter({"index":["a"*64]}), "a"*64)
        for values in ([""], ["a"*64, "b"*64], ["short"], ["A"*64]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                ki2validation.index_filter({"index":values})
