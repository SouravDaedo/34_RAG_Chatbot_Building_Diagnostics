"""Single source of truth for configuration. All env vars load here.

Never hardcode the Qdrant collection name or any credential elsewhere —
read it from this Settings object so environments can change purely through
the .env file.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=("config/.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── AWS RDS (SELECT-only, SSL) ──
    db_host: str = Field(default="", alias="DB_HOST")
    db_port: int = Field(default=5432, alias="DB_PORT")
    db_name: str = Field(default="building_diagnostics_dev", alias="DB_NAME")
    db_user: str = Field(default="", alias="DB_USER")
    db_password: str = Field(default="", alias="DB_PASSWORD")
    db_sslmode: str = Field(default="require", alias="DB_SSLMODE")

    # ── Qdrant ──
    qdrant_host: str = Field(default="localhost", alias="QDRANT_HOST")
    qdrant_port: int = Field(default=6333, alias="QDRANT_PORT")
    qdrant_collection: str = Field(
        default="building_diagnostics_knowledge_dev", alias="QDRANT_COLLECTION"
    )

    # ── Embeddings ──
    # Default: all-MiniLM-L6-v2 (384). Stronger option if ranking is still weak:
    # EMBEDDING_MODEL=BAAI/bge-base-en-v1.5 + EMBEDDING_DIM=768, then re-ingest
    # into a new QDRANT_COLLECTION (vectors are not compatible across models).
    embedding_model: str = Field(default="all-MiniLM-L6-v2", alias="EMBEDDING_MODEL")
    embedding_dim: int = Field(default=384, alias="EMBEDDING_DIM")

    # ── Retrieval ──
    # Cosine-similarity floor for the semantic path: a top hit scoring below this
    # is treated as "I don't know" rather than answered. Re-evaluate this default
    # against the question set for each building before overriding it.
    decline_score: float = Field(default=0.65, alias="DECLINE_SCORE")

    # ── LLM ──
    llm_provider: str = Field(default="anthropic", alias="LLM_PROVIDER")
    # Which provider writes the W6 answer: "anthropic" (Sonnet/Haiku) or "gemini"
    # (flash-lite, billed to our own key — keeps generation off the shared $15 cap).
    # Pluggable via building_diagnostics.generation.engine._PROVIDERS.
    generation_provider: str = Field(
        default="anthropic", alias="GENERATION_PROVIDER"
    )
    # Pin an exact model for generation (any provider). Empty → per-provider default
    # (Anthropic: Sonnet for FDD / Haiku otherwise; Gemini: gemini_model).
    generation_model: str = Field(default="", alias="GENERATION_MODEL")
    anthropic_api_key: str = Field(default="", alias="ANTHROPIC_API_KEY")
    anthropic_model: str = Field(default="claude-sonnet-4-6", alias="ANTHROPIC_MODEL")
    anthropic_light_model: str = Field(
        default="claude-haiku-4-5", alias="ANTHROPIC_LIGHT_MODEL"
    )
    # Query rewriter (W5): gemini-2.5-flash-lite, paid tier ($5 cap). Conditional —
    # fired only on low router confidence; see building_diagnostics/retrieval/rewriter.py.
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-2.5-flash-lite", alias="GEMINI_MODEL")

    # ── LLM pricing (USD per million tokens) ──
    # Defaults track the published rates; overridable via config/.env so cost
    # accounting (building_diagnostics/generation/cost.py) stays accurate against the $15/mo cap.
    anthropic_sonnet_input_price: float = Field(
        default=3.0, alias="ANTHROPIC_SONNET_INPUT_PRICE"
    )
    anthropic_sonnet_output_price: float = Field(
        default=15.0, alias="ANTHROPIC_SONNET_OUTPUT_PRICE"
    )
    anthropic_haiku_input_price: float = Field(
        default=1.0, alias="ANTHROPIC_HAIKU_INPUT_PRICE"
    )
    anthropic_haiku_output_price: float = Field(
        default=5.0, alias="ANTHROPIC_HAIKU_OUTPUT_PRICE"
    )
    gemini_input_price: float = Field(default=0.1, alias="GEMINI_INPUT_PRICE")
    gemini_output_price: float = Field(default=0.4, alias="GEMINI_OUTPUT_PRICE")

    # ── Evaluation ──
    eval_question_set: str = Field(
        default="evaluation/dev_questions.json", alias="EVAL_QUESTION_SET"
    )

    # ── Generation latency ──
    # Concise FDD mode: terser diagnosis + lower max_tokens (~34% faster, ~27% fewer
    # output tokens) at accuracy parity — confirmed by the A/B + LLM-judge over the
    # tier-2 dev set (scripts/latency_ab.py, W8). ON by default; set
    # GENERATION_CONCISE=false in config/.env to revert to the full-length diagnosis.
    # generate(concise=...) can also override per call.
    generation_concise: bool = Field(default=True, alias="GENERATION_CONCISE")

    # Real token streaming: /chat/stream emits the model's output as it is produced
    # (time-to-first-content ~11-15s for FDD, ~2s for chart captions, vs ~20-24s
    # blank), then verifies numbers with the hallucination guard and replaces the
    # answer if any failed — so the final text is always guard-checked. ON by
    # default. Set GENERATION_STREAMING=false in config/.env to revert to
    # the safe "generate fully, then replay word-by-word" path — no code change.
    generation_streaming: bool = Field(default=True, alias="GENERATION_STREAMING")

    # ── Local persistence (feedback + weekly KPI evaluation_runs) ──
    # One local SQLite DB holds both the `feedback` and `evaluation_runs` tables.
    # Local by design: RDS is SELECT-only and evaluation_runs is not part of the
    # source database design. See building_diagnostics.feedback.store.
    # Under evaluation/results (git-ignored + volume-mounted) so the KPI history
    # persists across container restarts and is inspectable from the host.
    feedback_db_path: str = Field(
        default="evaluation/results/building_diagnostics_local.db", alias="FEEDBACK_DB_PATH"
    )

    @property
    def rds_dsn(self) -> str:
        """psycopg2 connection string — always SSL."""
        return (
            f"host={self.db_host} port={self.db_port} dbname={self.db_name} "
            f"user={self.db_user} password={self.db_password} sslmode={self.db_sslmode}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
