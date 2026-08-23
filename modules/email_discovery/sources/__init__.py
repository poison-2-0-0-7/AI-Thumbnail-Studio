"""
modules/email_discovery/sources
================================
Package export for all source adapters.
"""

from __future__ import annotations

from modules.email_discovery.sources.agency_pages import AgencyPagesSource
from modules.email_discovery.sources.base_source import BaseSourceAdapter
from modules.email_discovery.sources.creator_website import CreatorWebsiteSource
from modules.email_discovery.sources.link_in_bio import LinkInBioSource
from modules.email_discovery.sources.public_contact_pages import PublicContactPagesSource
from modules.email_discovery.sources.public_profiles import PublicProfilesSource
from modules.email_discovery.sources.social_profiles import SocialProfilesSource
from modules.email_discovery.sources.video_description import VideoDescriptionSource
from modules.email_discovery.sources.youtube_about_dom import YouTubeAboutDOMSource
from modules.email_discovery.sources.youtube_about_playwright import YouTubeAboutPlaywrightSource
from modules.email_discovery.sources.youtube_links import YouTubeLinksSource

__all__ = [
    "BaseSourceAdapter",
    "YouTubeAboutDOMSource",
    "YouTubeAboutPlaywrightSource",
    "VideoDescriptionSource",
    "YouTubeLinksSource",
    "SocialProfilesSource",
    "LinkInBioSource",
    "CreatorWebsiteSource",
    "PublicContactPagesSource",
    "PublicProfilesSource",
    "AgencyPagesSource",
]
