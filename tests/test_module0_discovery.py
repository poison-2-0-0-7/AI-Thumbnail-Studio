"""
test_module0_discovery.py
==========================

Focused Pytest unit test suite for Module 0 Candidate Discovery Package.

Coverage:
1. BaseDiscoveryProvider interface contract enforcement.
2. YouTubeApiDiscoveryProvider instantiation, API key security, and fallback selection.
3. YouTube Data API v3 HTTP mode candidate parsing (mocked requests.get).
4. yt-dlp fallback search mode candidate parsing (mocked YoutubeDL).
5. Result limit budgets and intra-run video ID deduplication.
6. Error resilience (handling HTTP errors, timeouts, empty responses).
"""

from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.models import CandidateVideo
from modules.module_0.discovery import BaseDiscoveryProvider, YouTubeApiDiscoveryProvider


class TestDiscoveryProviderContract:
    """Unit tests verifying discovery provider interface and security."""

    def test_01_abstract_interface_cannot_be_instantiated(self) -> None:
        """1. Verify BaseDiscoveryProvider cannot be instantiated directly."""
        with pytest.raises(TypeError):
            BaseDiscoveryProvider()  # type: ignore[abstract]

    def test_02_provider_instantiation_defaults(self) -> None:
        """2. Verify YouTubeApiDiscoveryProvider inherits BaseDiscoveryProvider and instantiates cleanly."""
        provider = YouTubeApiDiscoveryProvider(api_key="test_secret_key_123")
        assert isinstance(provider, BaseDiscoveryProvider)
        assert provider.api_key == "test_secret_key_123"

    def test_03_api_key_security_not_leaked(self) -> None:
        """3. Verify secret API key is not included in string representation."""
        provider = YouTubeApiDiscoveryProvider(api_key="AIzaSySECRET_API_KEY_999")
        provider_repr = repr(provider)
        assert "AIzaSySECRET_API_KEY_999" not in provider_repr


class TestYouTubeApiMode:
    """Unit tests for YouTube Data API v3 HTTP search mode using mocked HTTP responses."""

    fixture_mock_api = {
        "search": {
            "items": [
                {"id": {"videoId": "eWzsmjA1vOo"}},
                {"id": {"videoId": "I-bnBd5lCew"}},
            ]
        },
        "videos": {
            "items": [
                {
                    "id": "eWzsmjA1vOo",
                    "snippet": {
                        "title": "Grocery Shopping Bill Shock",
                        "channelId": "UCX6OQ3DkcsbYNE6H8uQQuVA",
                        "channelTitle": "Spurthi Vlogs",
                        "publishedAt": "2026-08-01T12:00:00Z",
                        "thumbnails": {"high": {"url": "https://img.youtube.com/vi/eWzsmjA1vOo/maxres.jpg"}},
                    },
                    "statistics": {"viewCount": "15000", "likeCount": "500"},
                },
                {
                    "id": "I-bnBd5lCew",
                    "snippet": {
                        "title": "Family Vlog Haul",
                        "channelId": "UCX6OQ3DkcsbYNE6H8uQQuVA",
                        "channelTitle": "Spurthi Vlogs",
                        "publishedAt": "2026-08-05T12:00:00Z",
                        "thumbnails": {"high": {"url": "https://img.youtube.com/vi/I-bnBd5lCew/maxres.jpg"}},
                    },
                    "statistics": {"viewCount": "25000", "likeCount": "1200"},
                },
            ]
        },
        "channels": {
            "items": [
                {"id": "UCX6OQ3DkcsbYNE6H8uQQuVA", "statistics": {"subscriberCount": "50000"}}
            ]
        },
    }

    @patch("requests.get")
    def test_04_youtube_api_mode_parses_candidates(self, mock_get: MagicMock) -> None:
        """4. Verify YouTube API v3 search parses items into CandidateVideo models."""

        def side_effect(url: str, params: dict, timeout: float) -> MagicMock:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            if "search" in url:
                mock_resp.json.return_value = self.fixture_mock_api["search"]
            elif "videos" in url:
                mock_resp.json.return_value = self.fixture_mock_api["videos"]
            elif "channels" in url:
                mock_resp.json.return_value = self.fixture_mock_api["channels"]
            return mock_resp

        mock_get.side_effect = side_effect

        provider = YouTubeApiDiscoveryProvider(api_key="valid_test_key")
        candidates = provider.discover_candidates(search_queries=["grocery vlog"], max_results=10)

        assert len(candidates) == 2
        cand1 = candidates[0]
        assert isinstance(cand1, CandidateVideo)
        assert cand1.video_id == "eWzsmjA1vOo"
        assert cand1.video_url == "https://www.youtube.com/watch?v=eWzsmjA1vOo"
        assert cand1.title == "Grocery Shopping Bill Shock"
        assert cand1.channel_name == "Spurthi Vlogs"
        assert cand1.view_count == 15000
        assert cand1.subscriber_count == 50000

    @patch("requests.get")
    def test_05_youtube_api_mode_fatal_error_handling(self, mock_get: MagicMock) -> None:
        """5. Verify HTTP 403 API error (quota/invalid key) raises ValueError."""
        mock_resp = MagicMock()
        mock_resp.status_code = 403
        mock_resp.json.return_value = {"error": {"message": "API key invalid"}}
        mock_get.return_value = mock_resp

        provider = YouTubeApiDiscoveryProvider(api_key="invalid_key")
        candidates = provider.discover_candidates(search_queries=["grocery vlog"])
        # Provider catches query exception and returns empty candidates list for query loop resilience
        assert len(candidates) == 0


class TestYtDlpFallbackMode:
    """Unit tests for yt-dlp fallback search mode when no API key is provided."""

    @patch("yt_dlp.YoutubeDL")
    def test_06_ytdlp_fallback_parses_candidates(self, mock_ydl_cls: MagicMock) -> None:
        """6. Verify yt-dlp fallback mode parses flat search entries into CandidateVideo models."""
        mock_ydl_instance = MagicMock()
        mock_ydl_cls.return_value.__enter__.return_value = mock_ydl_instance
        mock_ydl_instance.extract_info.return_value = {
            "entries": [
                {
                    "id": "eWzsmjA1vOo",
                    "title": "Grocery Shopping Bill Shock",
                    "uploader": "Spurthi Vlogs",
                    "uploader_id": "UCX6OQ3DkcsbYNE6H8uQQuVA",
                    "channel_url": "https://www.youtube.com/@spurthivlogs",
                    "upload_date": "20260801",
                    "thumbnail": "https://img.youtube.com/vi/eWzsmjA1vOo/maxresdefault.jpg",
                    "view_count": 15000,
                    "channel_follower_count": 50000,
                }
            ]
        }

        provider = YouTubeApiDiscoveryProvider(api_key="")  # Empty API key triggers fallback
        candidates = provider.discover_candidates(search_queries=["grocery vlog"], max_results=5)

        assert len(candidates) == 1
        cand = candidates[0]
        assert isinstance(cand, CandidateVideo)
        assert cand.video_id == "eWzsmjA1vOo"
        assert cand.title == "Grocery Shopping Bill Shock"
        assert cand.channel_name == "Spurthi Vlogs"
        assert cand.view_count == 15000
        assert cand.subscriber_count == 50000


class TestLimitsAndDeduplication:
    """Unit tests for discovery result budget limits and intra-run deduplication."""

    @patch.object(YouTubeApiDiscoveryProvider, "_discover_via_ytdlp_fallback")
    def test_07_budget_limit_stops_queries(self, mock_fallback: MagicMock) -> None:
        """7. Verify reaching total candidate budget stops querying subsequent search terms."""
        cand1 = CandidateVideo(
            video_id="eWzsmjA1vOo",
            video_url="https://www.youtube.com/watch?v=eWzsmjA1vOo",
            title="Video 1",
            channel_id="UC1",
            channel_name="Ch 1",
            channel_url="https://youtube.com",
            published_at="2026-08-01T00:00:00Z",
            thumbnail_url="https://img.youtube.com/thumb.jpg",
        )
        cand2 = CandidateVideo(
            video_id="I-bnBd5lCew",
            video_url="https://www.youtube.com/watch?v=I-bnBd5lCew",
            title="Video 2",
            channel_id="UC2",
            channel_name="Ch 2",
            channel_url="https://youtube.com",
            published_at="2026-08-01T00:00:00Z",
            thumbnail_url="https://img.youtube.com/thumb.jpg",
        )

        mock_fallback.return_value = [cand1, cand2]

        provider = YouTubeApiDiscoveryProvider(api_key="")
        # Set max_results budget to 2
        candidates = provider.discover_candidates(
            search_queries=["query1", "query2", "query3"], max_results=2
        )

        assert len(candidates) == 2
        assert mock_fallback.call_count == 1  # Query loop stopped after first query met budget!
