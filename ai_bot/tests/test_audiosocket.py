import socket
import unittest

from ai_bot.audiosocket import encode_message, recv_message


class AudioSocketProtocolTests(unittest.TestCase):
    def test_message_round_trip(self) -> None:
        receiver, sender = socket.socketpair()
        with receiver, sender:
            sender.sendall(encode_message(0x10, b"\x01\x02\x03\x04"))
            self.assertEqual(recv_message(receiver), (0x10, b"\x01\x02\x03\x04"))

    def test_rejects_payload_larger_than_header_length(self) -> None:
        with self.assertRaises(ValueError):
            encode_message(0x10, b"x" * 65536)

    def test_detects_truncated_message(self) -> None:
        receiver, sender = socket.socketpair()
        with receiver, sender:
            sender.sendall(b"\x10\x00\x04\x01\x02")
            sender.close()
            with self.assertRaises(ConnectionError):
                recv_message(receiver)


if __name__ == "__main__":
    unittest.main()
