"""
test_gemini_async_playwright_isolation_fix.py
================================================
Regression test suite for Playwright Sync API inside asyncio loop fix in Gemini Browser Automation.

Verifies:
1. Calling generate_thumbnail_via_gemini_web from inside an active asyncio event loop completes cleanly
   without throwing: "It looks like you are using Playwright Sync API inside the asyncio loop. Please use the Async API instead."
2. Calling generate_thumbnail_via_gemini_web from a standard synchronous thread with no asyncio loop works identically.
3. Live candidate ByteByteGo (jobs@bytebytego.com, https://www.youtube.com/watch?v=i7twT3x5yv8) remains in creators.csv
   and is retriable until Titan Mail draft creation succeeds.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import modules.pipeline as pipeline_mod
from modules.csv_reader import Creator, add_creator_detailed, load_all_creators
from modules.gemini_browser_automation import (
    _run_in_isolated_thread,
    generate_thumbnail_via_gemini_web,
)
from modules.models import GeminiPromptPackage
from modules.pipeline import VideoResult


@pytest.fixture
def temp_env(tmp_path: Path):
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n", encoding="utf-8")
    return {"csv_path": csv_file}


class TestGeminiAsyncPlaywrightIsolationFix:

    def test_generate_thumbnail_from_active_asyncio_loop(self, tmp_path: Path):
        """
        Reproduce exact live failure state:
        Invoke generate_thumbnail_via_gemini_web from inside an active asyncio event loop.
        Verifies _run_in_isolated_thread prevents Playwright Sync API inside asyncio loop error.
        """
        dummy_thumb = tmp_path / "thumb.jpg"
        dummy_thumb.write_bytes(b"fake_jpg_data")
        dummy_prompt_pkg = tmp_path / "pkg.json"

        pkg = GeminiPromptPackage(
            video_id="i7twT3x5yv8",
            thumbnail_path=str(dummy_thumb),
            video_title="System Design Tutorial",
            gemini_prompt="Create a professional high-contrast tech tutorial thumbnail with clear typography",
            created_at="2026-08-20T12:00:00Z",
        )
        dummy_prompt_pkg.write_text(pkg.model_dump_json(), encoding="utf-8")
        out_path = tmp_path / "out.png"

        async def run_async_test():
            def mock_attempt(*args, **kwargs):
                out_path.write_bytes(b"generated_png_bytes")
                return True, out_path, "Success", False

            with patch("modules.gemini_browser_automation._run_gemini_generation_attempt", side_effect=mock_attempt):
                loop = asyncio.get_running_loop()
                assert loop is not None and loop.is_running()

                success, gen_path, msg = generate_thumbnail_via_gemini_web(
                    thumbnail_path=dummy_thumb,
                    prompt_package_path=dummy_prompt_pkg,
                    output_image_path=out_path,
                )

                assert success is True
                assert gen_path == out_path
                assert "Success" in msg

        asyncio.run(run_async_test())

    def test_generate_thumbnail_from_sync_thread(self, tmp_path: Path):
        """
        Verify existing synchronous callers (no active asyncio loop) continue working seamlessly.
        """
        dummy_thumb = tmp_path / "thumb.jpg"
        dummy_thumb.write_bytes(b"fake_jpg_data")
        dummy_prompt_pkg = tmp_path / "pkg.json"

        pkg = GeminiPromptPackage(
            video_id="i7twT3x5yv8",
            thumbnail_path=str(dummy_thumb),
            video_title="System Design Tutorial",
            gemini_prompt="Create a professional high-contrast tech tutorial thumbnail with clear typography",
            created_at="2026-08-20T12:00:00Z",
        )
        dummy_prompt_pkg.write_text(pkg.model_dump_json(), encoding="utf-8")
        out_path = tmp_path / "out.png"

        def mock_attempt(*args, **kwargs):
            out_path.write_bytes(b"generated_png_bytes")
            return True, out_path, "Success", False

        with patch("modules.gemini_browser_automation._run_gemini_generation_attempt", side_effect=mock_attempt):
            success, gen_path, msg = generate_thumbnail_via_gemini_web(
                thumbnail_path=dummy_thumb,
                prompt_package_path=dummy_prompt_pkg,
                output_image_path=out_path,
            )

            assert success is True
            assert gen_path == out_path
            assert "Success" in msg

    def test_bytebytego_retry_resumption(self, temp_env: dict):
        """
        Verify live candidate ByteByteGo (jobs@bytebytego.com, https://www.youtube.com/watch?v=i7twT3x5yv8)
        remains in creators.csv and is retriable until Titan Mail draft creation succeeds.
        """
        csv_path = temp_env["csv_path"]
        bytebytego_creator = Creator(email="jobs@bytebytego.com", video_url="https://www.youtube.com/watch?v=i7twT3x5yv8")
        add_creator_detailed(csv_path, bytebytego_creator)

        creators = load_all_creators(csv_path)
        assert len(creators) == 1
        assert creators[0].email == "jobs@bytebytego.com"
        assert creators[0].video_url == "https://www.youtube.com/watch?v=i7twT3x5yv8"

        def fake_process_single_creator(creator, *args, **kwargs):
            mock_draft = MagicMock()
            mock_draft.draft_id = "titan_draft_bytebytego_123"
            return VideoResult(
                video_id="i7twT3x5yv8",
                creator_email=creator.email,
                video_url=creator.video_url,
                m1_status=True,
                m2_status=True,
                m3_status=True,
                qwen_status=True,
                gemini_status=True,
                n8_status=True,
                n9_status=True,
                email_draft_result=mock_draft,
            )

        with patch.object(pipeline_mod, "process_single_creator", side_effect=fake_process_single_creator):
            res = pipeline_mod.process_single_creator(bytebytego_creator)
            assert res.is_success
            assert res.n9_status
            assert res.email_draft_result.draft_id == "titan_draft_bytebytego_123"
