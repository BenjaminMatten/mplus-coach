"""Multi-agent ADK application wiring for Mythic+ Warcraft Logs Coach.

Topology:
  mythic_plus_coach_coordinator (LlmAgent, Flash — routing, character tools, HITL actions)
  └── mythic_plus_coaching_pipeline (SequentialAgent)
      ├── 1. log_ingestion_agent (LlmAgent, Flash — WCL data & reference gathering)
      ├── 2. parallel_log_analysts (ParallelAgent — concurrent specialist analysis)
      │   ├── triage_and_survivability_analyst (LlmAgent, Flash, include_contents="none")
      │   ├── cooldown_and_reference_analyst (LlmAgent, Flash, include_contents="none")
      │   └── opener_and_gcd_analyst (LlmAgent, Flash, include_contents="none")
      └── 3. coaching_review_loop (LoopAgent, max_iterations=2 — generator-critic gate)
          ├── coaching_synthesizer_agent (LlmAgent, Pro, output_schema=StructuredCoachingReport)
          └── coaching_quality_critic_agent (LlmAgent, Pro, approve_coaching_draft exit_loop)
"""

from __future__ import annotations

from google.adk.agents import (  # type: ignore[import-untyped]
    LlmAgent,
    LoopAgent,
    ParallelAgent,
    SequentialAgent,
)
from google.adk.agents.context_cache_config import ContextCacheConfig  # type: ignore[import-untyped]
from google.adk.apps import (  # type: ignore[import-untyped]
    App,
    EventsCompactionConfig,
    ResumabilityConfig,
)
from google.adk.plugins import (  # type: ignore[import-untyped]
    ContextFilterPlugin,
    GlobalInstructionPlugin,
    LoggingPlugin,
    ReflectAndRetryToolPlugin,
)
from google.adk.tools.preload_memory_tool import PreloadMemoryTool  # type: ignore[import-untyped]
from google.genai import types  # type: ignore[import-untyped]

from mplus_coach.config import get_settings
from mplus_coach.memory import schedule_async_memory_consolidation
from mplus_coach.plugins import (
    GuardrailPolicyPlugin,
    ObservabilityIntentOutcomePlugin,
)
from mplus_coach.prompts import (
    COORDINATOR_INSTRUCTION,
    CRITIC_INSTRUCTION,
    ECONOMY_AND_REFERENCE_ANALYST_INSTRUCTION,
    GLOBAL_CONSTITUTION,
    LOG_INGESTION_INSTRUCTION,
    OPENER_AND_GCD_ANALYST_INSTRUCTION,
    SYNTHESIZER_INSTRUCTION,
    TRIAGE_ANALYST_INSTRUCTION,
    load_skill_rubric_excerpt,
)
from mplus_coach.schemas import StructuredCoachingReport
from mplus_coach.telemetry import configure_logging, configure_tracing
from mplus_coach.tools import (
    analyze_player_keystone_performance_tool,
    approve_coaching_draft_tool,
    audit_cooldown_and_potion_economy_tool,
    compare_player_against_reference_log_tool,
    export_next_key_coaching_card_tool,
    fetch_keystone_party_roster_tool,
    fetch_recent_mythic_plus_keys_tool,
    lookup_wcl_character_tool,
    remove_tracked_character_tool,
    save_tracked_character_tool,
)

settings = get_settings()
configure_logging(settings)
configure_tracing(settings)

DEFAULT_SAFETY_SETTINGS = [
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
        threshold=types.HarmBlockThreshold.BLOCK_LOW_AND_ABOVE,
    ),
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_HARASSMENT,
        threshold=types.HarmBlockThreshold.BLOCK_LOW_AND_ABOVE,
    ),
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
        threshold=types.HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
    ),
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
        threshold=types.HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
    ),
]


def _gen_config(temperature: float = 0.2) -> types.GenerateContentConfig:
  return types.GenerateContentConfig(
      temperature=temperature,
      safety_settings=DEFAULT_SAFETY_SETTINGS,
  )


# Stage 1 (Fast model): Fetch and validate Warcraft Logs evidence into session state.
log_ingestion_agent = LlmAgent(
    name="log_ingestion_agent",
    model=settings.fast_model,
    description="Fetches Warcraft Logs character runs, party roster, player metrics, cooldown economy, and optional reference log deltas.",
    instruction=LOG_INGESTION_INSTRUCTION,
    generate_content_config=_gen_config(temperature=0.1),
    tools=[
        lookup_wcl_character_tool,
        fetch_recent_mythic_plus_keys_tool,
        fetch_keystone_party_roster_tool,
        analyze_player_keystone_performance_tool,
        audit_cooldown_and_potion_economy_tool,
        compare_player_against_reference_log_tool,
    ],
    output_key="log_evidence",
)

# Stage 2 (Fast model, parallel, stateless context isolation via include_contents="none"):
triage_and_survivability_analyst = LlmAgent(
    name="triage_and_survivability_analyst",
    model=settings.fast_model,
    description="Audits key timer context, deaths, damage taken, and tank safety gates from log_evidence.",
    instruction=TRIAGE_ANALYST_INSTRUCTION,
    include_contents="none",
    generate_content_config=_gen_config(temperature=0.1),
    output_key="triage_findings",
)

cooldown_and_reference_analyst = LlmAgent(
    name="cooldown_and_reference_analyst",
    model=settings.fast_model,
    description="Audits major cooldowns, trinkets, potions, and side-by-side reference CPM deltas from log_evidence.",
    instruction=ECONOMY_AND_REFERENCE_ANALYST_INSTRUCTION,
    include_contents="none",
    generate_content_config=_gen_config(temperature=0.1),
    output_key="economy_and_ref_findings",
)

opener_and_gcd_analyst = LlmAgent(
    name="opener_and_gcd_analyst",
    model=settings.fast_model,
    description="Audits boss opener sequencing and GCD gaps or refuses cleanly when timeline events are absent.",
    instruction=OPENER_AND_GCD_ANALYST_INSTRUCTION,
    include_contents="none",
    generate_content_config=_gen_config(temperature=0.1),
    output_key="opener_findings",
)

parallel_log_analysts = ParallelAgent(
    name="parallel_log_analysts",
    description="Runs Triage/Survivability, Cooldown/Reference, and Opener/GCD analysts concurrently.",
    sub_agents=[
        triage_and_survivability_analyst,
        cooldown_and_reference_analyst,
        opener_and_gcd_analyst,
    ],
)

# Stage 3 (Reasoning Pro model, Generator-Critic Loop):
# Note: coaching_synthesizer_agent intentionally carries NO tools so output_schema is strictly honored.
coaching_synthesizer_agent = LlmAgent(
    name="coaching_synthesizer_agent",
    model=settings.reasoning_model,
    description="Synthesizes verified analyst findings into a schema-validated StructuredCoachingReport.",
    instruction=SYNTHESIZER_INSTRUCTION,
    include_contents="none",
    generate_content_config=_gen_config(temperature=0.2),
    output_schema=StructuredCoachingReport,
    output_key="coaching_draft",
)

coaching_quality_critic_agent = LlmAgent(
    name="coaching_quality_critic_agent",
    model=settings.reasoning_model,
    description="Verifies no-fabrication, tank-safety, and 3-item coaching card invariants before exiting the review loop.",
    instruction=CRITIC_INSTRUCTION,
    include_contents="none",
    generate_content_config=_gen_config(temperature=0.1),
    tools=[approve_coaching_draft_tool],
    output_key="critic_feedback",
)

coaching_review_loop = LoopAgent(
    name="coaching_review_loop",
    description="Self-evaluation generator-critic loop gating final coaching quality and tank safety.",
    sub_agents=[coaching_synthesizer_agent, coaching_quality_critic_agent],
    max_iterations=2,
)

mythic_plus_coaching_pipeline = SequentialAgent(
    name="mythic_plus_coaching_pipeline",
    description="End-to-end Mythic+ Warcraft Logs review workflow: ingest -> parallel analysis -> critic-gated coaching card.",
    sub_agents=[
        log_ingestion_agent,
        parallel_log_analysts,
        coaching_review_loop,
    ],
)

# Root Coordinator (Fast model): handles routing, character CRUD, HITL exports, and async memory recall/save.
root_agent = LlmAgent(
    name="mythic_plus_coach_coordinator",
    model=settings.fast_model,
    description="Mythic+ Warcraft Logs AI Coach coordinator for log triage, tracked character management, and coaching card export.",
    instruction=COORDINATOR_INSTRUCTION,
    generate_content_config=_gen_config(temperature=0.2),
    tools=[
        PreloadMemoryTool(),
        lookup_wcl_character_tool,
        fetch_recent_mythic_plus_keys_tool,
        fetch_keystone_party_roster_tool,
        save_tracked_character_tool,
        remove_tracked_character_tool,
        export_next_key_coaching_card_tool,
    ],
    sub_agents=[mythic_plus_coaching_pipeline],
    after_agent_callback=schedule_async_memory_consolidation,
)

# Top-level ADK App wiring compaction, caching, resumability (HITL), guardrails, retries, and observability plugins.
app = App(
    name="mplus_coach",
    root_agent=root_agent,
    plugins=[
        GlobalInstructionPlugin(
            global_instruction=GLOBAL_CONSTITUTION + load_skill_rubric_excerpt()
        ),
        GuardrailPolicyPlugin(
            model_armor_template=settings.model_armor_template,
            settings=settings,
        ),
        ObservabilityIntentOutcomePlugin(settings=settings),
        ReflectAndRetryToolPlugin(
            max_retries=2,
            throw_exception_if_retry_exceeded=False,
        ),
        ContextFilterPlugin(num_invocations_to_keep=8),
        LoggingPlugin(),
    ],
    events_compaction_config=EventsCompactionConfig(
        compaction_interval=4,
        overlap_size=1,
        token_threshold=12000,
        event_retention_size=6,
    ),
    context_cache_config=ContextCacheConfig(
        min_tokens=2048,
        ttl_seconds=1800,
        cache_intervals=10,
    ),
    resumability_config=ResumabilityConfig(is_resumable=True),
)
