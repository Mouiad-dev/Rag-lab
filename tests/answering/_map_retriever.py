from rag_foundry_techniques.kinds import RetrievalResult, RetrievedChunk


class MapRetriever:
    """Query text to chunk-text markers; unknown queries return nothing. Counts calls per query."""

    def __init__(self, records, mapping, tamper=None):
        self.records = records
        self.mapping = mapping
        self.tamper = tamper or {}
        self.calls = []

    def pick(self, marker):
        for record in self.records:
            if marker in record.text:
                return record
        raise AssertionError(marker)

    async def retrieve(self, query):
        self.calls.append(query)
        hits = []
        seen = set()
        for marker in self.mapping.get(query, ()):
            record = self.pick(marker)
            if record.id in seen:
                continue
            seen.add(record.id)
            rank = len(hits) + 1
            text = self.tamper.get(record.id, record.text)
            hits.append(
                RetrievedChunk(
                    chunk_id=record.id,
                    extraction_view_id=record.extraction_view_id,
                    start=record.start,
                    end=record.end,
                    block_ids=record.block_ids,
                    text=text,
                    score=1.0,
                    rank=rank,
                )
            )
        return RetrievalResult(technique_id="R02", grounding="corpus", index_version_id="iv", hits=tuple(hits))
