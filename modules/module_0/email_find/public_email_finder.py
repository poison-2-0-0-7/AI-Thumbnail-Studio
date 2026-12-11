"""
public_email_finder.py
======================
Multi-source creator contact email discovery engine for Module 0 — YouTube Prospect Discovery.

Strict Priority Order:
1. YouTube Channel About business email interface (via persistent multi-account browser resolver, confidence: 0.95)
2. YouTube Channel About description & external bio links (Linktree, beacons.ai, agency, confidence: 0.90)
3. YouTube Video description (business inquiries line, confidence: 0.85)
4. Creator's publicly linked website contact page (confidence: 0.85)

Guarantees:
- NEVER GUESS OR INFER EMAIL ADDRESSES.
- Only return contact information explicitly published by the creator in accessible public sources.
- Rotates across 4 Google browser profiles for direct YouTube About requests.
"""

from __future__ import annotations

import json
import re
from typing import Any, List, Optional, Set, Tuple
import urllib.parse

import requests
from loguru import logger

from modules.config import EMAIL_PATTERN, MODULE0_REQUEST_TIMEOUT_SECONDS
from modules.models import CandidateVideo, CreatorContact

DISALLOWED_EMAIL_DOMAINS: Set[str] = {
    "youtube.com",
    "google.com",
    "googleapis.com",
    "example.com",
    "domain.com",
    "sentry.io",
    "wixpress.com",
    "shopify.com",
    "cloudflare.com",
    "w3.org",
    "schema.org",
    "github.com",
    "wordpress.org",
    "gravatar.com",
}

DISALLOWED_EMAIL_PREFIXES: Set[str] = {
    "support",
    "privacy",
    "copyright",
    "no-reply",
    "noreply",
    "help",
    "info",
    "admin",
    "billing",
    "abuse",
    "security",
    "postmaster",
    "hostmaster",
    "webmaster",
    "mailer-daemon",
}

DISALLOWED_WEBSITE_DOMAINS: Set[str] = {
    "youtube.com",
    "youtu.be",
    "google.com",
    "instagram.com",
    "twitter.com",
    "x.com",
    "facebook.com",
    "tiktok.com",
    "patreon.com",
    "twitch.tv",
    "discord.gg",
    "discord.com",
    "spotify.com",
    "apple.com",
    "linkedin.com",
    "reddit.com",
    "threads.net",
    "amazon.com",
    "amzn.to",
    "bit.ly",
    "goo.gl",
    "t.co",
}

EMAIL_EXTRACT_REGEX = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
URL_EXTRACT_REGEX = re.compile(r"https?://(?:www\.)?([A-Za-z0-9.-]+\.[A-Za-z]{2,})(?:/[^\s\"'<>]*)?")


def is_valid_creator_email(email_str: str) -> bool:
    """Validate email format and filter out platform/junk emails."""
    if not email_str or not isinstance(email_str, str):
        return False

    clean_email = email_str.strip().lower()
    if not re.match(EMAIL_PATTERN, clean_email):
        return False

    if "@" not in clean_email:
        return False

    prefix, domain = clean_email.split("@", 1)

    if domain in DISALLOWED_EMAIL_DOMAINS:
        return False

    if any(domain.endswith("." + d) for d in DISALLOWED_EMAIL_DOMAINS):
        return False

    if prefix in DISALLOWED_EMAIL_PREFIXES:
        return False

    if any(
        clean_email.endswith(ext)
        for ext in [".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".bmp", ".css", ".js"]
    ):
        return False

    return True


def rank_email_candidates(emails: list[str], creator_name: Optional[str] = None) -> list[str]:
    """Rank valid emails prioritizing explicit business/contact prefixes and creator association."""
    unique_emails = list(dict.fromkeys(emails))
    preferred_prefixes = (
        "business",
        "contact",
        "booking",
        "mgmt",
        "press",
        "inquiries",
        "collab",
        "sponsor",
        "creator",
        "hello",
        "hi",
    )

    def score(e: str) -> int:
        pts = 0
        p, _ = e.split("@", 1)
        if any(p.startswith(pref) or p == pref for pref in preferred_prefixes):
            pts += 10
        if creator_name:
            c_norm = re.sub(r"[^a-z0-9]", "", creator_name.lower())
            if c_norm and len(c_norm) >= 3 and (c_norm in p or c_norm in e):
                pts += 5
        return pts

    return sorted(unique_emails, key=score, reverse=True)


def resolve_canonical_channel_url(
    candidate: CandidateVideo,
    session: Optional[requests.Session] = None,
) -> Optional[str]:
    """
    Ensures candidate has a valid, canonical creator channel URL.
    Resolves from channel_handle, channel_id, channel_url, or video_id page metadata.
    NEVER returns a watch URL (e.g. /watch?v=...).
    """
    c_url = (getattr(candidate, "channel_url", "") or "").strip()
    if c_url and "/watch" not in c_url.lower() and "v=" not in c_url.lower():
        if "youtube.com" in c_url.lower() or "youtu.be" in c_url.lower():
            return c_url.rstrip("/")

    c_handle = getattr(candidate, "channel_handle", None)
    if c_handle:
        handle = str(c_handle).strip()
        if not handle.startswith("@"):
            handle = f"@{handle}"
        return f"https://www.youtube.com/{handle}"

    c_id = getattr(candidate, "channel_id", "")
    if c_id and str(c_id).startswith("UC"):
        return f"https://www.youtube.com/channel/{c_id}"

    v_id = candidate.video_id
    if v_id and re.match(r"^[A-Za-z0-9_-]{11}$", v_id):
        watch_url = f"https://www.youtube.com/watch?v={v_id}"
        sess = session or requests.Session()
        try:
            resp = sess.get(
                watch_url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"},
                timeout=6.0,
            )
            if resp.status_code == 200:
                html = resp.text
                handle_match = re.search(r'"ownerProfileUrl"\s*:\s*"http[s]?://www\.youtube\.com/(@[^"]+)"', html)
                if handle_match:
                    return f"https://www.youtube.com/{handle_match.group(1)}"

                channel_match = re.search(r'"channelId"\s*:\s*"(UC[^"]+)"', html)
                if channel_match:
                    return f"https://www.youtube.com/channel/{channel_match.group(1)}"

                canonical_match = re.search(r'<link\s+rel="canonical"\s+href="(https://www\.youtube\.com/(?:channel/|@)[^"]+)"', html)
                if canonical_match:
                    return canonical_match.group(1).rstrip("/")
        except Exception as exc:
            logger.debug(f"[EMAIL_DISCOVERY] Failed to resolve channel URL from watch page for video {v_id}: {exc}")

    return None


class PublicEmailFinder:
    """
    Multi-source public creator contact email discovery engine with priority order:
    1. YouTube Channel About Business Email Interface (Browser Pool)
    2. YouTube Channel About Description & Bio Links
    3. YouTube Video Description
    4. Creator's Public Website Contact Pages
    """

    def __init__(
        self,
        request_timeout: float = MODULE0_REQUEST_TIMEOUT_SECONDS,
        session: Optional[requests.Session] = None,
        resolver: Optional[Any] = None,
    ) -> None:
        self.request_timeout = request_timeout
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": "AI-Thumbnail-Studio-Prospector/1.0"})
        self._resolver = resolver

    def _get_resolver(self) -> Any:
        if self._resolver is None:
            from modules.module_0.email_find.youtube_business_email import (
                YouTubeBusinessEmailResolver,
            )

            self._resolver = YouTubeBusinessEmailResolver()
        return self._resolver

    def find_public_email(
        self,
        candidate: CandidateVideo,
        channel_description: Optional[str] = None,
    ) -> CreatorContact:
        """
        Locate creator business email in priority order with explicit structured failure classification.

        Returns:
            CreatorContact model populated with discovered contact and detailed discovery_status.
        """
        logger.info(
            f"[EMAIL_DISCOVERY] video_id={candidate.video_id} creator='{candidate.channel_name}' channel_url='{candidate.channel_url}'"
        )

        # Step 1: Resolve canonical channel URL
        canonical_channel_url = resolve_canonical_channel_url(candidate, self.session)
        if canonical_channel_url:
            logger.info(f"[EMAIL_DISCOVERY] stage=CHANNEL_RESOLUTION status=SUCCESS channel_url={canonical_channel_url}")
        else:
            logger.warning(f"[EMAIL_DISCOVERY] stage=CHANNEL_RESOLUTION status=ERROR channel_url='{candidate.channel_url}'")

        browser_result = None

        # -------------------------------------------------------------
        # PRIORITY 1: YouTube Channel About Business Email Interface (Browser)
        # -------------------------------------------------------------
        try:
            resolver = self._get_resolver()
            browser_result = resolver.resolve_business_email(
                candidate,
                channel_url=canonical_channel_url or candidate.channel_url,
            )
            from modules.module_0.email_find.youtube_business_email import YouTubeBusinessEmailStatus

            if browser_result and browser_result.has_email and browser_result.contact:
                logger.info(f"[EMAIL_DISCOVERY] stage=EMAIL_EXTRACTION status=FOUND email={browser_result.contact.email}")
                logger.info(f"[EMAIL_DISCOVERY] final_status=FOUND email={browser_result.contact.email} source=youtube_business_email")
                return CreatorContact(
                    email=browser_result.contact.email,
                    source="youtube_business_email",
                    confidence_score=0.95,
                    raw_snippet=browser_result.contact.raw_snippet,
                    discovery_status="FOUND",
                    verification_occurred=browser_result.verification_occurred,
                )
            elif browser_result:
                logger.info(
                    f"[EMAIL_DISCOVERY] stage=VIEW_EMAIL_CONTROL status={browser_result.status.value} reason='{browser_result.reason}'"
                )
        except Exception as exc:
            logger.warning(f"[EMAIL_DISCOVERY] Priority 1 resolver exception for {candidate.video_id}: {exc}")
            from modules.module_0.email_find.youtube_business_email import (
                YouTubeBusinessEmailResult,
                YouTubeBusinessEmailStatus,
            )
            browser_result = YouTubeBusinessEmailResult(
                status=YouTubeBusinessEmailStatus.BROWSER_LAUNCH_ERROR,
                reason=f"Unhandled resolver exception: {exc}",
            )

        # -------------------------------------------------------------
        # PRIORITY 2: YouTube Channel About Description Text & Bio Links
        # -------------------------------------------------------------
        about_contact, channel_links = self._check_channel_about_text_and_links(
            candidate=candidate,
            explicit_channel_description=channel_description,
        )
        if about_contact and about_contact.email:
            logger.info(f"[EMAIL_DISCOVERY] final_status=FOUND email={about_contact.email} source=youtube_channel_about")
            return CreatorContact(
                email=about_contact.email,
                source="youtube_channel_about",
                confidence_score=0.90,
                raw_snippet=about_contact.raw_snippet,
                discovery_status="FOUND",
            )

        # -------------------------------------------------------------
        # PRIORITY 3: YouTube Video Description
        # -------------------------------------------------------------
        desc_contact = self._check_video_description(candidate=candidate)
        if desc_contact and desc_contact.email:
            logger.info(f"[EMAIL_DISCOVERY] final_status=FOUND email={desc_contact.email} source=youtube_video_description")
            return CreatorContact(
                email=desc_contact.email,
                source="youtube_video_description",
                confidence_score=0.85,
                raw_snippet=desc_contact.raw_snippet,
                discovery_status="FOUND",
            )

        # -------------------------------------------------------------
        # PRIORITY 4: Creator's Public Website & Contact Subpages
        # -------------------------------------------------------------
        creator_website_urls = self._extract_creator_website_urls(
            channel_links=channel_links,
            video_description=candidate.description,
        )

        for site_url in creator_website_urls[:2]:
            website_contact = self._check_creator_website_pages(
                website_url=site_url,
                creator_name=candidate.channel_name,
            )
            if website_contact and website_contact.email:
                logger.info(f"[EMAIL_DISCOVERY] final_status=FOUND email={website_contact.email} source=creator_website")
                return CreatorContact(
                    email=website_contact.email,
                    source="creator_website",
                    confidence_score=0.85,
                    raw_snippet=website_contact.raw_snippet,
                    discovery_status="FOUND",
                )

        # -------------------------------------------------------------
        # FALLBACK CLASSIFICATION: Classify exact technical failure vs Genuine Absence
        # -------------------------------------------------------------
        from modules.module_0.email_find.youtube_business_email import YouTubeBusinessEmailStatus

        discovery_status = "NOT_FOUND"
        failure_reason = "Genuine absence of public creator contact email across all accessible sources"
        verif_occurred = False

        if browser_result:
            verif_occurred = browser_result.verification_occurred
            st = browser_result.status
            if st == YouTubeBusinessEmailStatus.NO_BUSINESS_EMAIL:
                discovery_status = "NOT_FOUND"
                failure_reason = browser_result.reason or "Genuine absence of public creator business email"
            elif st in (YouTubeBusinessEmailStatus.VERIFICATION_REQUIRED, YouTubeBusinessEmailStatus.VERIFICATION_TIMEOUT):
                discovery_status = "VERIFICATION_TIMEOUT" if st == YouTubeBusinessEmailStatus.VERIFICATION_TIMEOUT else "VERIFICATION_REQUIRED"
                failure_reason = browser_result.reason or "YouTube verification challenge presented"
            elif st == YouTubeBusinessEmailStatus.BROWSER_LAUNCH_ERROR:
                discovery_status = "BROWSER_ERROR"
                failure_reason = browser_result.reason or "Browser context launch failure"
            elif st in (YouTubeBusinessEmailStatus.PAGE_LOAD_ERROR, YouTubeBusinessEmailStatus.NAVIGATION_ERROR):
                discovery_status = "NAVIGATION_ERROR"
                failure_reason = browser_result.reason or "Channel About page navigation error"
            elif st in (
                YouTubeBusinessEmailStatus.EMAIL_EXTRACTION_ERROR,
                YouTubeBusinessEmailStatus.YOUTUBE_ERROR,
                YouTubeBusinessEmailStatus.INVALID_EMAIL,
            ):
                discovery_status = "EXTRACTION_ERROR"
                failure_reason = browser_result.reason or "Button clicked but revealed text extraction failed"
            elif st == YouTubeBusinessEmailStatus.QUOTA_EXHAUSTED:
                discovery_status = "RATE_LIMITED"
                failure_reason = browser_result.reason or "YouTube daily request limit reached"
            else:
                discovery_status = "EXTRACTION_ERROR"
                failure_reason = browser_result.reason or f"Technical extraction failure: {st}"

        logger.info(
            f"[EMAIL_DISCOVERY] final_status={discovery_status} email=None reason='{failure_reason}'"
        )
        return CreatorContact(
            email=None,
            source="none",
            confidence_score=0.0,
            raw_snippet=None,
            discovery_status=discovery_status,
            failure_reason=failure_reason,
            verification_occurred=verif_occurred,
        )

    def _check_channel_about_text_and_links(
        self,
        candidate: CandidateVideo,
        explicit_channel_description: Optional[str] = None,
    ) -> Tuple[Optional[CreatorContact], list[str]]:
        """Extract emails and external website links directly from channel about metadata."""
        discovered_links: list[str] = []

        if explicit_channel_description:
            matches = EMAIL_EXTRACT_REGEX.findall(explicit_channel_description)
            valid_emails = [e for e in matches if is_valid_creator_email(e)]
            if valid_emails:
                ranked = rank_email_candidates(valid_emails, candidate.channel_name)
                best = ranked[0]
                return (
                    CreatorContact(
                        email=best,
                        source="youtube_channel_about",
                        confidence_score=0.90,
                        raw_snippet=f"Channel About: {best}",
                    ),
                    [],
                )

        channel_url = (candidate.channel_url or "").strip()
        if not channel_url and candidate.channel_id:
            channel_url = f"https://www.youtube.com/channel/{candidate.channel_id}"

        if not channel_url:
            return None, []

        about_url = f"{channel_url.rstrip('/')}/about"
        try:
            resp = self.session.get(about_url, timeout=self.request_timeout)
            if resp.status_code == 200:
                html = resp.text

                # 1. Parse ytInitialData JSON view models
                m = re.search(r'var ytInitialData = ({.*?});</script>', html, re.DOTALL)
                if not m:
                    m = re.search(r'ytInitialData\s*=\s*({.+?});', html, re.DOTALL)
                if m:
                    try:
                        data = json.loads(m.group(1))

                        def _find_keys(obj, target_key):
                            if isinstance(obj, dict):
                                for k, v in obj.items():
                                    if k == target_key:
                                        yield v
                                    yield from _find_keys(v, target_key)
                            elif isinstance(obj, list):
                                for item in obj:
                                    yield from _find_keys(item, target_key)

                        for lvm in _find_keys(data, "channelExternalLinkViewModel"):
                            title_obj = lvm.get("title", {})
                            title = (title_obj.get("content", "") if isinstance(title_obj, dict) else str(title_obj)) or ""
                            link_obj = lvm.get("link", {})
                            link_content = (link_obj.get("content", "") if isinstance(link_obj, dict) else str(link_obj)) or ""

                            if link_content and is_valid_creator_email(link_content):
                                return (
                                    CreatorContact(
                                        email=link_content.strip().lower(),
                                        source="youtube_channel_about",
                                        confidence_score=0.95,
                                        raw_snippet=f"Channel About link [{title}]: {link_content}",
                                    ),
                                    [],
                                )

                            runs = link_obj.get("commandRuns", []) if isinstance(link_obj, dict) else []
                            if runs and isinstance(runs, list):
                                on_tap_url = runs[0].get("onTap", {}).get("urlEndpoint", {}).get("url", "")
                                if on_tap_url:
                                    parsed_tap = urllib.parse.urlparse(on_tap_url)
                                    qs = urllib.parse.parse_qs(parsed_tap.query)
                                    if "q" in qs:
                                        for q_val in qs["q"]:
                                            unquoted_q = urllib.parse.unquote(q_val).strip()
                                            if is_valid_creator_email(unquoted_q):
                                                return (
                                                    CreatorContact(
                                                        email=unquoted_q.lower(),
                                                        source="youtube_channel_about",
                                                        confidence_score=0.95,
                                                        raw_snippet=f"Channel About redirect [{title}]: {unquoted_q}",
                                                    ),
                                                    [],
                                                )
                                            elif unquoted_q.startswith("http") and not any(d in unquoted_q.lower() for d in DISALLOWED_WEBSITE_DOMAINS):
                                                discovered_links.append(unquoted_q)
                    except Exception:
                        pass

                # 2. Extract unquoted redirect URLs in HTML
                for match in re.finditer(r'q=([A-Za-z0-9._%+-]+(?:%40|@)[A-Za-z0-9.-]+\.[A-Za-z]{2,})', html):
                    unquoted = urllib.parse.unquote(match.group(1)).strip().lower()
                    if is_valid_creator_email(unquoted):
                        return (
                            CreatorContact(
                                email=unquoted,
                                source="youtube_channel_about",
                                confidence_score=0.95,
                                raw_snippet=f"Channel About redirect link: {unquoted}",
                            ),
                            [],
                        )

                # 3. Direct HTML regex matches
                matches = EMAIL_EXTRACT_REGEX.findall(html)
                valid = [e for e in matches if is_valid_creator_email(e)]
                if valid:
                    ranked = rank_email_candidates(valid, candidate.channel_name)
                    best = ranked[0]
                    return (
                        CreatorContact(
                            email=best,
                            source="youtube_channel_about",
                            confidence_score=0.90,
                            raw_snippet=f"Channel About text: {best}",
                        ),
                        [],
                    )

                url_matches = URL_EXTRACT_REGEX.findall(html)
                for u in url_matches:
                    u_clean = u.lower()
                    if not any(d in u_clean for d in DISALLOWED_WEBSITE_DOMAINS):
                        discovered_links.append(f"https://{u}")
        except Exception:
            pass

        return None, discovered_links

    def _check_video_description(self, candidate: CandidateVideo) -> Optional[CreatorContact]:
        """Extract explicit business contact email from video description."""
        if not candidate.description:
            return None

        desc = candidate.description
        matches = EMAIL_EXTRACT_REGEX.findall(desc)
        valid_emails = [e for e in matches if is_valid_creator_email(e)]
        if not valid_emails:
            return None

        ranked = rank_email_candidates(valid_emails, candidate.channel_name)
        best = ranked[0]
        return CreatorContact(
            email=best,
            source="youtube_video_description",
            confidence_score=0.85,
            raw_snippet=f"Video Description: {best}",
        )

    def _extract_creator_website_urls(
        self,
        channel_links: list[str],
        video_description: Optional[str] = None,
    ) -> list[str]:
        """Collect potential creator website URLs from links and description."""
        urls = list(channel_links)
        if video_description:
            for match in URL_EXTRACT_REGEX.finditer(video_description):
                full_url = match.group(0)
                domain = match.group(1).lower()
                if not any(d in domain for d in DISALLOWED_WEBSITE_DOMAINS):
                    urls.append(full_url)
        return list(dict.fromkeys(urls))

    def _check_creator_website_pages(
        self,
        website_url: str,
        creator_name: Optional[str] = None,
    ) -> Optional[CreatorContact]:
        """Search creator website homepage and common contact subpages for public emails."""
        base_url = website_url.rstrip("/")
        # Check homepage first, then common contact/about subpaths
        target_urls = [website_url]
        if not any(base_url.endswith(p) for p in ["/contact", "/about", "/contact-us"]):
            target_urls.extend([
                f"{base_url}/contact",
                f"{base_url}/about",
                f"{base_url}/contact-us",
            ])

        for target_url in target_urls:
            try:
                resp = self.session.get(target_url, timeout=min(6.0, self.request_timeout))
                if resp.status_code == 200:
                    html = resp.text
                    # First check explicit mailto links
                    mailto_matches = re.findall(r"href=['\"]mailto:([^'\">\?]+)", html, re.IGNORECASE)
                    valid_mailto = [e.strip().lower() for e in mailto_matches if is_valid_creator_email(e)]
                    if valid_mailto:
                        ranked = rank_email_candidates(valid_mailto, creator_name)
                        best = ranked[0]
                        return CreatorContact(
                            email=best,
                            source="creator_website",
                            confidence_score=0.85,
                            raw_snippet=f"Website mailto link {target_url}: {best}",
                        )

                    # Next check regex matches on page text
                    matches = EMAIL_EXTRACT_REGEX.findall(html)
                    valid = [e for e in matches if is_valid_creator_email(e)]
                    if valid:
                        ranked = rank_email_candidates(valid, creator_name)
                        best = ranked[0]
                        return CreatorContact(
                            email=best,
                            source="creator_website",
                            confidence_score=0.85,
                            raw_snippet=f"Website {target_url}: {best}",
                        )
            except Exception:
                continue

        return None

    def close(self) -> None:
        """Close underlying resolver browser context if open."""
        if self._resolver is not None and hasattr(self._resolver, "close"):
            try:
                self._resolver.close()
            except Exception:
                pass
            self._resolver = None
