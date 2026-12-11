"""Deterministic GitHub repository search fetcher."""

import json
from datetime import datetime, timedelta
from urllib.parse import urlparse

from pydantic import SecretStr

from rag_foundry_scout.config import GithubSources
from rag_foundry_scout.fetchers._common import clean_text
from rag_foundry_scout.fetchers.http import GuardedClient, GuardedFetchError
from rag_foundry_scout.models import Candidate, SourceRef
from rag_foundry_scout.ports import FetchBatch

API_URL = "https://api.github.com/search/repositories"


class GithubFetcher:
    def __init__(self, client: GuardedClient, config: GithubSources, *, token: SecretStr | None = None) -> None:
        self.client = client
        self.config = config
        self._token = token

    async def fetch(self, since: datetime, limit: int) -> FetchBatch:
        if limit <= 0:
            return FetchBatch()
        now = self.client.now()
        cutoff = max(since, now - timedelta(days=self.config.lookback_days)).date().isoformat()
        query = [f"topic:{topic}" for topic in self.config.topics]
        query.extend((f"stars:>={self.config.min_stars}", f"pushed:>={cutoff}"))
        headers = {"Accept": "application/vnd.github+json"}
        if self._token is not None:
            secret = self._token.get_secret_value()
            if secret:
                headers["Authorization"] = f"Bearer {secret}"
        try:
            body = await self.client.get(
                API_URL,
                params={"q": " ".join(query), "per_page": min(limit, 100), "sort": "updated", "order": "desc"},
                headers=headers,
            )
            payload = json.loads(body)
            retrieved = self.client.now()
            if not isinstance(payload, dict) or not isinstance(payload.get("items", []), list):
                return FetchBatch(error_codes=("response_invalid",))
            candidates: list[Candidate] = []
            errors: list[str] = []
            for item in payload.get("items", []):
                if not isinstance(item, dict):
                    continue
                repo = clean_text(item.get("full_name") if isinstance(item.get("full_name"), str) else None, 300)
                url = item.get("html_url")
                stars = item.get("stargazers_count")
                if not repo or not isinstance(url, str) or not isinstance(stars, int) or stars < 0:
                    continue
                parsed = urlparse(url)
                if parsed.scheme != "https" or (parsed.hostname or "").casefold() != "github.com":
                    errors.append("item_invalid")
                    continue
                description = item.get("description")
                try:
                    candidates.append(
                        Candidate(
                            source=SourceRef(url=url, retrieved_at=retrieved, kind="github"),
                            title=repo,
                            summary=clean_text(description if isinstance(description, str) else None, 2000),
                            github_repo=repo,
                            stars=stars,
                        )
                    )
                except ValueError:
                    errors.append("item_invalid")
                    continue
                if len(candidates) >= limit:
                    break
            return FetchBatch(items=tuple(candidates), error_codes=tuple(dict.fromkeys(errors)))
        except GuardedFetchError as exc:
            return FetchBatch(error_codes=(exc.code,))
        except (ValueError, TypeError, RecursionError):
            return FetchBatch(error_codes=("response_invalid",))
