"""RSS 2.0 and Atom feed fetcher."""

from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

from pydantic import ValidationError

from rag_foundry_scout.config import FeedSources
from rag_foundry_scout.fetchers._common import clean_text, parsed_date, xml_root
from rag_foundry_scout.fetchers.http import GuardedClient, GuardedFetchError
from rag_foundry_scout.models import Candidate, SourceRef
from rag_foundry_scout.ports import FetchBatch

ATOM = "http://www.w3.org/2005/Atom"
CONTENT = "http://purl.org/rss/1.0/modules/content/"


class FeedFetcher:
    def __init__(self, client: GuardedClient, config: FeedSources) -> None:
        self.client = client
        self.config = config

    async def fetch(self, since: datetime, limit: int) -> FetchBatch:
        if limit <= 0:
            return FetchBatch()
        items: list[Candidate] = []
        errors: list[str] = []
        for feed_url in self.config.allowlist:
            if len(items) >= limit:
                break
            try:
                body = await self.client.get(feed_url)
                root = xml_root(body)
                retrieved = self.client.now()
                if root.tag == f"{{{ATOM}}}feed":
                    entries, invalid = self._atom_entries(root, feed_url, retrieved, since)
                elif root.tag == "rss":
                    channel = root.find("channel")
                    entries, invalid = (
                        self._rss_entries(channel, feed_url, retrieved, since) if channel is not None else ([], False)
                    )
                else:
                    errors.append("feed_format_unsupported")
                    continue
                if invalid:
                    errors.append("item_invalid")
                items.extend(entries[: limit - len(items)])
            except GuardedFetchError as exc:
                errors.append(exc.code)
            except (ValueError, TypeError, RecursionError):
                errors.append("feed_invalid")
        return FetchBatch(items=tuple(items), error_codes=tuple(dict.fromkeys(errors)))

    @staticmethod
    def _build(
        link: str, feed_url: str, retrieved: datetime, title: str, summary: str, published: datetime | None
    ) -> Candidate | None:
        try:
            return Candidate(
                source=SourceRef(url=urljoin(feed_url, link), retrieved_at=retrieved, kind="feed"),
                title=title,
                summary=summary,
                published_at=published,
            )
        except (ValidationError, ValueError):
            return None

    @staticmethod
    def _atom_entries(root, feed_url: str, retrieved: datetime, since: datetime) -> tuple[list[Candidate], bool]:
        result: list[Candidate] = []
        invalid = False
        for entry in root.findall(f"{{{ATOM}}}entry"):
            title = clean_text(entry.findtext(f"{{{ATOM}}}title"), 300)
            summary = clean_text(entry.findtext(f"{{{ATOM}}}summary") or entry.findtext(f"{{{CONTENT}}}encoded"), 2000)
            published = parsed_date(entry.findtext(f"{{{ATOM}}}published") or entry.findtext(f"{{{ATOM}}}updated"))
            if published and published < since:
                continue
            link = next(
                (
                    node.get("href")
                    for node in entry.findall(f"{{{ATOM}}}link")
                    if node.get("rel", "alternate") == "alternate" and node.get("href")
                ),
                feed_url,
            )
            built = FeedFetcher._build(link, feed_url, retrieved, title, summary, published)
            if built is None:
                invalid = True
            else:
                result.append(built)
        return result, invalid

    @staticmethod
    def _rss_entries(channel, feed_url: str, retrieved: datetime, since: datetime) -> tuple[list[Candidate], bool]:
        result: list[Candidate] = []
        invalid = False
        for item in channel.findall("item"):
            title = clean_text(item.findtext("title"), 300)
            summary = clean_text(item.findtext("description") or item.findtext(f"{{{CONTENT}}}encoded"), 2000)
            date_text = item.findtext("pubDate")
            published = None
            if date_text:
                try:
                    published = parsedate_to_datetime(date_text).astimezone(retrieved.tzinfo)
                except (TypeError, ValueError, OverflowError):
                    published = None
            if published and published < since:
                continue
            link = item.findtext("link") or feed_url
            built = FeedFetcher._build(link, feed_url, retrieved, title, summary, published)
            if built is None:
                invalid = True
            else:
                result.append(built)
        return result, invalid
