import socket
import struct


_HEADER = struct.Struct("!BH")


def encode_message(message_type: int, payload: bytes = b"") -> bytes:
    if len(payload) > 65535:
        raise ValueError("AudioSocket payload exceeds the 16-bit length limit")
    return _HEADER.pack(message_type, len(payload)) + payload


def recv_exact(connection: socket.socket, length: int) -> bytes | None:
    chunks = bytearray()
    while len(chunks) < length:
        chunk = connection.recv(length - len(chunks))
        if not chunk:
            if not chunks:
                return None
            raise ConnectionError("AudioSocket closed during a message")
        chunks.extend(chunk)
    return bytes(chunks)


def recv_message(connection: socket.socket) -> tuple[int, bytes] | None:
    header = recv_exact(connection, _HEADER.size)
    if header is None:
        return None

    message_type, payload_length = _HEADER.unpack(header)
    payload = recv_exact(connection, payload_length)
    if payload is None:
        raise ConnectionError("AudioSocket closed before the message payload")
    return message_type, payload
