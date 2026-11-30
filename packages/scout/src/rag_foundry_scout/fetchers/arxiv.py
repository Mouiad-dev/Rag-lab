"""Deterministic arXiv Atom API fetcher."""

from datetime import datetime, timedelta

from rag_foundry_scout.config import ArxivSources
from rag_foundry_scout.fetchers._common import arxiv_id, clean_text, parsed_date, xml_root
from rag_foundry_scout.fetchers.http import GuardedClient, GuardedFetchError
from rag_foundry_scout.models import Candidate, SourceRef
from rag_foundry_scout.ports import FetchBatch

ATOM = "http://www.w3.org/2005/Atom"
ARXIV = "http://arxiv.org/schemas/atom"
API_URL = "https://export.arxiv.org/api/query"


class ArxivFetcher:
    def __init__(self, client: GuardedClient, config: ArxivSources) -> None:
        self.client = client
        self.config = config

    async def fetch(self, since: datetime, limit: int) -> FetchBatch:
        if limit <= 0:
            return FetchBatch()
        now = self.client.now()
        cutoff = max(since, now - timedelta(days=self.config.lookback_days)).strftime("%Y%m%d")
        filters = [f"cat:{category}" for category in self.config.categories]
        categories = " OR ".join(filters) if filters else "all:*"
        terms = " OR ".join(f'all:"{term.replace(chr(34), chr(32))}"' for term in self.config.query_terms)
        query = f"({categories})"
        if terms:
            query += f" AND ({terms})"
        query += f" AND submittedDate:[{cutoff}0000 TO {now.strftime('%Y%m%d')}2359]"
        try:
            body = await self.client.get(
                API_URL,
                params={
                    "search_query": query,
                    "start": 0,
                    "max_results": min(limit, 2000),
                    "sortBy": "submittedDate",
                    "sortOrder": "descending",
                },
            )
            root = xml_root(body)
            retrieved = self.client.now()
            candidates: list[Candidate] = []
            invalid = False
            for entry in root.findall(f"{{{ATOM}}}entry"):
                raw_id = entry.findtext(f"{{{ATOM}}}id")
                identifier = arxiv_id(raw_id)
                title = clean_text(entry.findtext(f"{{{ATOM}}}title"), 300)
                if not identifier or not title:
                    invalid = True
                    continue
                summary = clean_text(entry.findtext(f"{{{ATOM}}}summary"), 2000)
                doi = entry.findtext(f"{{{ARXIV}}}doi")
                try:
                    candidates.append(
                        Candidate(
                            source=SourceRef(
                                url=f"https://arxiv.org/abs/{identifier}", retrieved_at=retrieved, kind="arxiv"
                            ),
                            title=title,
                            summary=summary,
                            arxiv_id=identifier,
                            doi=clean_text(doi, 300) or None,
                            published_at=parsed_date(entry.findtext(f"{{{ATOM}}}published")),
                        )
                    )
                except ValueError:
                    invalid = True
                    continue
                if len(candidates) >= limit:
                    break
            return FetchBatch(items=tuple(candidates), error_codes=("item_invalid",) if invalid else ())
        except GuardedFetchError as exc:
            return FetchBatch(error_codes=(exc.code,))
        except (ValueError, TypeError):
            return FetchBatch(error_codes=("source_invalid",))
