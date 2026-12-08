import unittest

from xuntian.jj_bridge import adapt_jj_packet
from xuntian.experience import build_research_packet


class JJBridgeTests(unittest.TestCase):
    def packet(self):
        return dict(sha256="synthetic", created_at="2026-11-04T20:00:00+08:00",
            as_of="2026-11-04T19:00:00+08:00", mode="strict", memories=[],
            origins={"origin": {"path":"E:/test/source.json", "sha256":"synthetic"}},
            sources=[dict(id="m",platform="qq",group_id="g",time="2026-11-02T10:00:00+08:00",
                evidence_kind="chat",captured_at="2026-11-04T18:00:00+08:00",author_key="u",display_name="J",
                text="Reply",chat_sources=[{"source":"origin","index":2}],
                reply=[{"type":"reply","data":{"referencedMessageId":"target"}}])])

    def test_native_reply_list_and_acquisition_clock_survive_adapter(self):
        result = adapt_jj_packet(self.packet(), verify_packet=lambda value: None)
        source = result["sources"][0]
        self.assertEqual(source["references"][0]["source_id"], "qq:g:target")
        before = build_research_packet("2026-11-04T17:59:59+08:00", result["sources"])
        self.assertEqual(before["sources"], [])
        after = build_research_packet("2026-11-04T18:00:00+08:00", result["sources"])
        self.assertEqual(after["sources"][0]["id"], "qq:g:m")

    def test_unknown_acquisition_never_inferred_from_message_time(self):
        packet=self.packet()
        del packet["sources"][0]["captured_at"]
        result=adapt_jj_packet(packet,verify_packet=lambda value: None)
        self.assertIsNone(result["sources"][0]["acquired_at"])
        self.assertEqual(build_research_packet(packet["as_of"],result["sources"])["sources"],[])

    def test_native_verifier_failure_stops_import(self):
        def reject(packet):
            raise ValueError("Packet hash mismatch")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            adapt_jj_packet(self.packet(),verify_packet=reject)


if __name__ == "__main__":
    unittest.main()
