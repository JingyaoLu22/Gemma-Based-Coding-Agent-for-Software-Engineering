"""Run the swegemma CLI with the history compaction of the competition.

On Kaggle the harness summarizes the history once a prompt reaches 14,336 tokens
(HARNESS_README.md, section 7.2). The CLI has no option for it and never compacts.
"""
import functools
import os
import sys

from google.adk.apps._configs import EventsCompactionConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
from google.adk.models.lite_llm import LiteLlm
from swegemma import cli

MODEL = "openai/gemma-4-31b-it-qat-w4a16-ct"

# Named explicitly because ADK cannot derive a summarizer from a SequentialAgent.
summarizer = LlmEventSummarizer(llm=LiteLlm(model=MODEL, api_base=os.environ["OPENAI_BASE_URL"], api_key="EMPTY"))
compaction = EventsCompactionConfig(
    summarizer=summarizer, compaction_interval=15, overlap_size=2, token_threshold=14336, event_retention_size=5
)
cli.EvalConfig = functools.partial(cli.EvalConfig, events_compaction_config=compaction)

if __name__ == "__main__":
    sys.exit(cli.main())
