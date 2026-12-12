"""
youtube_about_dom.py
====================
Source 1: YouTube channel About page public rendered DOM.
"""

from __future__ import annotations

import re
import requests
import json
import urllib.parse
from typing import Any

from modules.email_discovery.models import CandidateEmail, DiscoveryContext, SourceAttempt
from modules.email_discovery.sources.base_source import BaseSourceAdapter
from modules.email_discovery.states import EmailDiscoveryStatus, EvidenceType, SourceType
from modules.email_discovery.validators import (
    associate_creator_match_reason,
    extract_candidate_emails,
    rank_email_candidates,
    validate_and_filter_emails,
)


COMPONENT_SELECTORS = [
    ("yt-attributed-string#description-container", r'<yt-attributed-string[^>]*id=["\']description-container["\'][^>]*>(.*?)</yt-attributed-string>'),
    ("ytd-channel-tagline-renderer", r'<ytd-channel-tagline-renderer[^>]*>(.*?)</ytd-channel-tagline-renderer>'),
    ("#about-container", r'<div[^>]*id=["\']about-container["\'][^>]*>(.*?)</div>'),
    ("mailto href", r'href=["\']mailto:([^"\'>\?]+)'),
]


def _find_keys(obj: Any, target_key: str):
    """Recursively yields values for a target dictionary key in nested JSON structure."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == target_key:
                yield v
            yield from _find_keys(v, target_key)
    elif isinstance(obj, list):
        for item in obj:
            yield from _find_keys(item, target_key)


class YouTubeAboutDOMSource(BaseSourceAdapter):
    """Inspects publicly rendered DOM text, web components, and ytInitialData of YouTube channel About page."""

    source_type = SourceType.YOUTUBE_ABOUT_DOM

    def _execute_discovery(self, context: DiscoveryContext) -> SourceAttempt:
        text_snippets: list[tuple[str, str, float]] = []

        if context.channel_description:
            text_snippets.append(("context.channel_description", context.channel_description, 0.90))

        channel_url = context.channel_url
        if not channel_url and context.channel_id:
            channel_url = f"https://www.youtube.com/channel/{context.channel_id}"

        target_url = f"{channel_url.rstrip('/')}/about" if channel_url else None

        if target_url:
            sess = context.http_session or requests.Session()
            try:
                resp = sess.get(
                    target_url,
                    headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                        "Accept-Language": "en-US,en;q=0.9",
                    },
                    timeout=self.timeout_seconds,
                )
                if resp.status_code == 200:
                    html_content = resp.text

                    # 1. Parse ytInitialData JSON view models
                    m = re.search(r'var ytInitialData = ({.*?});</script>', html_content, re.DOTALL)
                    if not m:
                        m = re.search(r'ytInitialData\s*=\s*({.+?});', html_content, re.DOTALL)
                    if m:
                        try:
                            data = json.loads(m.group(1))

                            # channelExternalLinkViewModel (e.g. Gmail -> email address)
                            for lvm in _find_keys(data, "channelExternalLinkViewModel"):
                                title_obj = lvm.get("title", {})
                                title = (title_obj.get("content", "") if isinstance(title_obj, dict) else str(title_obj)) or ""
                                link_obj = lvm.get("link", {})
                                link_content = (link_obj.get("content", "") if isinstance(link_obj, dict) else str(link_obj)) or ""

                                if link_content:
                                    text_snippets.append((f"channelExternalLinkViewModel ({title})", link_content, 0.95))

                                runs = link_obj.get("commandRuns", []) if isinstance(link_obj, dict) else []
                                if runs and isinstance(runs, list):
                                    on_tap_url = runs[0].get("onTap", {}).get("urlEndpoint", {}).get("url", "")
                                    if on_tap_url:
                                        parsed_tap = urllib.parse.urlparse(on_tap_url)
                                        qs = urllib.parse.parse_qs(parsed_tap.query)
                                        if "q" in qs:
                                            for q_val in qs["q"]:
                                                text_snippets.append((f"channelExternalLinkViewModel redirect ({title})", urllib.parse.unquote(q_val), 0.95))

                            # aboutChannelViewModel
                            for avm in _find_keys(data, "aboutChannelViewModel"):
                                desc = avm.get("description", "")
                                if isinstance(desc, dict):
                                    desc = desc.get("content", "")
                                if desc and isinstance(desc, str):
                                    text_snippets.append(("aboutChannelViewModel.description", desc, 0.90))

                            # channelAboutFullMetadataRenderer
                            for fam in _find_keys(data, "channelAboutFullMetadataRenderer"):
                                desc_obj = fam.get("description", {})
                                desc_text = desc_obj.get("simpleText", "") if isinstance(desc_obj, dict) else str(desc_obj)
                                if desc_text:
                                    text_snippets.append(("channelAboutFullMetadataRenderer.description", desc_text, 0.90))

                        except Exception:
                            pass

                    # 2. Parse web components specifically first to preserve tag-level evidence
                    for tag_name, pattern in COMPONENT_SELECTORS:
                        matches = re.findall(pattern, html_content, re.DOTALL | re.IGNORECASE)
                        for snippet in matches:
                            text_snippets.append((tag_name, snippet, 0.90))

                    # 3. Parse unquoted redirect query parameters
                    for match in re.finditer(r'q=([A-Za-z0-9._%+-]+(?:%40|@)[A-Za-z0-9.-]+\.[A-Za-z]{2,})', html_content):
                        unquoted = urllib.parse.unquote(match.group(1)).strip()
                        text_snippets.append(("url_redirect_query", unquoted, 0.95))

                    # 4. Fallback to general DOM body text
                    text_snippets.append(("document.body", html_content, 0.90))
            except Exception:
                pass

        candidates: list[CandidateEmail] = []
        seen_emails: set[str] = set()

        for element_name, raw_text, base_conf in text_snippets:
            if element_name == "mailto href" or "redirect" in element_name or "channelExternalLinkViewModel" in element_name:
                raw_extracted = [raw_text] if "@" in raw_text else extract_candidate_emails(raw_text)
            else:
                raw_extracted = extract_candidate_emails(raw_text)

            valid_emails = validate_and_filter_emails(raw_extracted, creator_name=context.channel_name)

            if valid_emails:
                ranked = rank_email_candidates(valid_emails, context.channel_name)
                for email_str in ranked:
                    if email_str not in seen_emails:
                        seen_emails.add(email_str)
                        match_reason = associate_creator_match_reason(email_str, context.channel_name)
                        candidates.append(
                            CandidateEmail(
                                email=email_str,
                                normalized_email=email_str.lower(),
                                source_type=self.source_type,
                                source_url=target_url or context.channel_url,
                                evidence_type=EvidenceType.PUBLIC_RENDERED_TEXT,
                                confidence=base_conf,
                                creator_match_reason=match_reason,
                                raw_snippet=f"Rendered DOM [{element_name}]: {email_str}",
                            )
                        )

        if candidates:
            return SourceAttempt(
                source=self.source_type,
                status=EmailDiscoveryStatus.EMAIL_FOUND,
                candidates=candidates,
                source_url=target_url,
                evidence=f"Found {len(candidates)} email(s) in public About DOM ({candidates[0].raw_snippet})",
            )

        return SourceAttempt(
            source=self.source_type,
            status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            candidates=[],
            source_url=target_url,
            evidence="No email exposed in public About DOM text or web components",
        )
