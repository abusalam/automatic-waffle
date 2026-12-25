import io
import json
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import TimeoutError as FutureTimeoutError
from pathlib import Path
from unittest.mock import Mock, call, patch

import server


class AICallContextTests(unittest.TestCase):
    def test_fast_model_reply_does_not_play_filler(self) -> None:
        response = ("Hello.", [{"role": "assistant", "content": "Hello."}])
        future = Mock()
        future.result.return_value = response
        connection = Mock()

        with patch.object(server, "send_audio") as mock_send_audio:
            result = server.wait_for_reply_with_filler(
                future,
                connection,
                lambda: b"filler audio",
            )

        self.assertEqual(result, response)
        future.result.assert_called_once_with(timeout=1.0)
        mock_send_audio.assert_not_called()

    def test_slow_model_reply_plays_one_filler_after_one_second(self) -> None:
        response = ("Hello.", [{"role": "assistant", "content": "Hello."}])
        future = Mock()
        future.result.side_effect = [FutureTimeoutError(), response]
        future.done.return_value = False
        connection = Mock()

        with patch.object(server, "send_audio") as mock_send_audio:
            result = server.wait_for_reply_with_filler(
                future,
                connection,
                lambda: b"filler audio",
            )

        self.assertEqual(result, response)
        self.assertEqual(
            future.result.call_args_list,
            [call(timeout=1.0), call()],
        )
        mock_send_audio.assert_called_once_with(connection, b"filler audio")

    def test_context_is_consumed_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "calls.sqlite3"
            context_id = "883e5a87254d4aa688a6c6312e6b8f13"
            with patch.object(server, "DATABASE_PATH", database):
                with sqlite3.connect(database) as connection:
                    connection.execute(
                        "CREATE TABLE ai_call_contexts "
                        "(context_id TEXT PRIMARY KEY, prompt TEXT NOT NULL, created_at REAL NOT NULL)"
                    )
                    connection.execute(
                        "INSERT INTO ai_call_contexts VALUES (?, ?, ?)",
                        (context_id, "Check the delivery status.", time.time()),
                    )

                self.assertEqual(server.consume_ai_call_context(context_id), "Check the delivery status.")
                self.assertEqual(server.consume_ai_call_context(context_id), "")

    def test_ai_turn_is_visible_while_model_response_is_pending(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "calls.sqlite3"
            recording_id = "883e5a87254d4aa688a6c6312e6b8f13"
            messages = [
                {"role": "system", "content": "Be concise."},
                {"role": "user", "content": "नमस्ते"},
            ]
            with patch.object(server, "DATABASE_PATH", database):
                with sqlite3.connect(database) as connection:
                    connection.execute(
                        "CREATE TABLE ai_call_turns ("
                        "recording_id TEXT, turn_index INTEGER, messages_json TEXT, "
                        "response TEXT, status TEXT, error TEXT, created_at REAL, "
                        "PRIMARY KEY(recording_id, turn_index))"
                    )
                    connection.execute(
                        "CREATE TABLE ai_call_sessions ("
                        "recording_id TEXT PRIMARY KEY, status TEXT, started_at REAL, finished_at REAL)"
                    )

                server.start_ai_call(recording_id)
                server.store_ai_prompt(recording_id, 1, messages)

                with sqlite3.connect(database) as connection:
                    row = connection.execute(
                        "SELECT messages_json, response, status FROM ai_call_turns "
                        "WHERE recording_id = ? AND turn_index = ?",
                        (recording_id, 1),
                    ).fetchone()
                    call_status = connection.execute(
                        "SELECT status FROM ai_call_sessions WHERE recording_id = ?",
                        (recording_id,),
                    ).fetchone()[0]
                self.assertEqual(json.loads(row[0]), messages)
                self.assertEqual(row[1], "")
                self.assertEqual(row[2], "pending")
                self.assertEqual(call_status, "active")

                server.complete_ai_turn(recording_id, 1, "नमस्कार")
                server.finish_ai_call(recording_id)
                with sqlite3.connect(database) as connection:
                    row = connection.execute(
                        "SELECT response, status FROM ai_call_turns "
                        "WHERE recording_id = ? AND turn_index = ?",
                        (recording_id, 1),
                    ).fetchone()
                    call_status = connection.execute(
                        "SELECT status FROM ai_call_sessions WHERE recording_id = ?",
                        (recording_id,),
                    ).fetchone()[0]
        self.assertEqual(row[0], "नमस्कार")
        self.assertEqual(row[1], "complete")
        self.assertEqual(call_status, "completed")

    def test_call_context_is_added_to_system_message(self) -> None:
        prompts = []

        def respond(request, timeout):
            self.assertEqual(prompts[0], json.loads(request.data)["messages"])
            return io.BytesIO(b'{"message":{"content":"I can help with that."}}')

        with patch.object(server, "urlopen", side_effect=respond) as mock_urlopen:
            answer, messages = server.generate_reply(
                "http://ollama:11434",
                {"ollama_model": "test", "call_context": "Check the delivery status."},
                [],
                "Where is my order?",
                on_prompt=prompts.append,
            )

        self.assertEqual(answer, "I can help with that.")
        self.assertEqual(prompts, [messages])
        self.assertIn("Check the delivery status.", messages[0]["content"])

    def test_only_enabled_language_is_prompted_and_used_for_voice(self) -> None:
        for enabled, disabled, language_name in (
            ("en", "hi", "English"),
            ("hi", "en", "Hindi"),
        ):
            with self.subTest(language=language_name):
                response = io.BytesIO(b'{"message":{"content":"I can help with that."}}')
                settings = {
                    "ollama_model": "test",
                    f"language_{enabled}_enabled": "true",
                    f"language_{disabled}_enabled": "false",
                }
                with patch.object(server, "urlopen", return_value=response) as mock_urlopen:
                    _, messages = server.generate_reply(
                        "http://ollama:11434",
                        settings,
                        [],
                        "नमस्ते",
                    )

                payload = json.loads(mock_urlopen.call_args.args[0].data)
                self.assertIn(
                    f"Only {language_name} responses are enabled",
                    messages[0]["content"],
                )
                self.assertEqual(server.select_voice_language(settings, disabled, "नमस्ते"), enabled)

    def test_both_enabled_preserves_detected_language_voice_selection(self) -> None:
        settings = {
            "language_en_enabled": "true",
            "language_hi_enabled": "true",
        }
        self.assertEqual(server.select_voice_language(settings, "hi", "Hello"), "hi")
        self.assertEqual(server.select_voice_language(settings, "en", "नमस्ते"), "hi")

    def test_at_least_one_response_language_must_be_enabled(self) -> None:
        settings = {
            "language_en_enabled": "false",
            "language_hi_enabled": "false",
        }
        with self.assertRaisesRegex(RuntimeError, "Enable at least one"):
            server.enabled_response_languages(settings)


if __name__ == "__main__":
    unittest.main()
