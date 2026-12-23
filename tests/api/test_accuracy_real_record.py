"""`summarize_record` reads what the real frozen runner writes, not a hand-made record."""

import asyncio
import json
import types
from pathlib import Path

from rag_foundry_api.accuracy import summarize_record
from rag_foundry_domain.errors import IndexingError
from rag_foundry_evaluation import TechniqueSpec, build_run_config, index_fingerprint, run_experiment
from rag_foundry_indexing import register_builtin_plugins
from rag_foundry_techniques import TechniqueRegistry, load_catalogue

from tests.evaluation._corpus import bound_index, build_dataset
from tests.indexing._lexical_embedder import LexicalTestEmbedder
from tests.indexing._paired_fixture import CASES

ROOT = Path(__file__).resolve().parents[2]
QUESTION = {row[0]: row[3] for row in CASES}
PARAGRAPH = {row[0]: row[4] for row in CASES}
# Validation cases, one per verdict, and one missed dev case that must stay out of the validation list.
ROWS = (
    ("en-club", "en", (), "dev"),
    ("id-ar", "ar", (), "validation"),  # right piece first: nothing to review
    ("mixed", "mixed", (), "validation"),  # right piece at rank 2
    ("en-variant", "en", (), "validation"),  # right piece never returned
    ("ar-diacritic", "ar", (), "validation"),  # the search raises
    ("unanswerable", "en", (), "validation"),
)


def _write_record(rows=ROWS):
    """Run the real runner; only the order of the returned pieces is scripted."""

    async def run():
        (owner, index, version), binding = await bound_index(LexicalTestEmbedder())
        chunks = await index.list_chunks(owner, version.id, limit=100)

        def hits(case_id):
            right = [c for c in chunks if c.text == PARAGRAPH[case_id]]
            wrong = [c for c in chunks if c.text != PARAGRAPH[case_id]]
            return {"id-ar": right + wrong[:1], "mixed": wrong[:1] + right}.get(case_id, wrong[:2])

        class Scripted:
            async def retrieve(self, question):
                case_id = next(key for key, value in QUESTION.items() if value == question)
                if case_id == "ar-diacritic":
                    raise IndexingError("empty_query")
                return types.SimpleNamespace(
                    hits=[
                        types.SimpleNamespace(
                            extraction_view_id=c.extraction_view_id,
                            start=c.start,
                            end=c.end,
                            rank=rank,
                            score=1.0 / rank,
                            text=c.text,
                        )
                        for rank, c in enumerate(hits(case_id), 1)
                    ]
                )

        registry = TechniqueRegistry(load_catalogue(ROOT / "config/techniques.json"))
        register_builtin_plugins(registry)
        dataset = build_dataset(rows)
        config = build_run_config(
            dataset,
            registry=registry,
            techniques=(TechniqueSpec(label="words", technique_id="R03", config={"k": 5}),),
            index_fingerprint=await index_fingerprint(owner, index, version, binding),
            code_version="code-1",
        )
        output = await run_experiment(
            dataset,
            config,
            binding=binding,
            registry=registry,
            factory=lambda *_args: Scripted(),
            scope=owner,
            index=index,
            version=version,
        )
        return json.loads(output.results_json)

    return asyncio.run(run())


REVIEW = [("ar-diacritic", "error", None), ("en-variant", "not_found", None), ("mixed", "found_late", 2)]


def _review(view):
    return [(row.case_id, row.verdict, row.first_relevant_rank) for row in view["review"]]


def test_every_field_is_read_from_a_real_record():
    view = summarize_record(_write_record())
    assert view["split"] == "validation"
    assert _review(view) == REVIEW
    assert {row.technique_label for row in view["review"]} == {"words"}
    (score,) = view["techniques"]
    assert (score.label, score.technique_id) == ("words", "R03")
    assert (score.n_cases, score.n_answerable, score.n_errors) == (5, 4, 1)
    assert score.hit_rate_at_5 == score.recall_at_5 == 0.5  # 2 of 4
    assert score.mrr == 0.375  # (1 + 1/2) / 4
    assert score.ndcg_at_5 == 0.407732  # (1 + 1/log2(3)) / 4


def _without_row_split(record):
    for row in record["cases"]:
        del row["split"]
    return record


def test_old_record_with_one_split_still_gives_its_review_rows():
    record = _without_row_split(_write_record(ROWS[1:]))
    assert _review(summarize_record(record)) == REVIEW


def test_old_record_with_two_splits_stays_readable_without_mixing_the_splits():
    new = _write_record()
    expected = summarize_record(new)["techniques"]
    view = summarize_record(_without_row_split(new))
    assert view["techniques"] == expected
    assert view["review"] == []
