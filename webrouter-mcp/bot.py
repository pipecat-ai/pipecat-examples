#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD 2-Clause License
#

"""Web search and page reading - Pipecat Voice Agent.

The bot answers questions about the live web. It connects to the WebRouter MCP
server over stdio with ``MCPClient`` and gives the LLM two of its tools:

- ``search``: find pages for a query
- ``extract``: read a page and return its text

WebRouter runs both with no API key. If a backend fails, it tries the next one
available.

Required AI services:
- Deepgram (Speech-to-Text)
- OpenAI (LLM)
- Cartesia (Text-to-Speech)

Run the bot using::

    uv run bot.py
"""

import os
import shutil

from dotenv import load_dotenv
from loguru import logger
from mcp import StdioServerParameters
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker, ProcessorUnusablePolicy
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.mcp_service import MCPClient
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.base_transport import BaseTransport
from pipecat.workers.runner import WorkerRunner

load_dotenv(override=True)

SYSTEM_INSTRUCTION = (
    "You are a helpful voice assistant in a call. You can look things up on the web. "
    "When a question needs current or specific facts, call search, then call extract on "
    "the most relevant result to read the page before you answer. "
    "Say which site the answer came from. "
    "Your output will be spoken aloud, so keep replies short and avoid lists, markdown, "
    "URLs and emojis."
)

# The tools the LLM may call.
WEB_TOOLS = ["search", "extract"]


def webrouter_server_params() -> StdioServerParameters:
    """Start the WebRouter MCP server that `uv sync` installed with this example."""
    return StdioServerParameters(
        command=shutil.which("web-router-mcp") or "web-router-mcp",
        # The MCP SDK passes only a few safe variables (PATH, HOME, ...) to the
        # server, so the bot's own API keys stay in this process.
        env={
            # Serve only the tools this bot uses.
            "WEB_ROUTER_MCP_TOOLS": ",".join(WEB_TOOLS),
            # Don't read a .env file, so the server runs keyless even when started
            # next to this bot's .env.
            "WEB_ROUTER_MCP_CWD_ENV": "off",
            "WEB_ROUTER_MCP_REMEMBERED_ENV": "off",
            # Cap the page text returned to the LLM, in characters.
            "WEB_ROUTER_MCP_MAX_CHARS": "8000",
        },
    )


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    logger.info("Starting bot")

    stt = DeepgramSTTService(api_key=os.environ["DEEPGRAM_API_KEY"])

    tts = CartesiaTTSService(
        api_key=os.environ["CARTESIA_API_KEY"],
        settings=CartesiaTTSService.Settings(
            voice="71a7ad14-091c-4e8e-a314-022ece01c121",  # British Reading Lady
        ),
    )

    llm = OpenAILLMService(
        api_key=os.environ["OPENAI_API_KEY"],
        settings=OpenAILLMService.Settings(
            system_instruction=SYSTEM_INSTRUCTION,
        ),
    )

    # https://github.com/Nimbleway/webrouter
    mcp = MCPClient(server_params=webrouter_server_params(), tools_filter=WEB_TOOLS)

    context = LLMContext(
        messages=[
            {
                "role": "user",
                "content": "Say hello and offer to look something up on the web.",
            }
        ],
        tools=await mcp.tools(),
    )
    # Silero VAD and smart turn detection are on by default.
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(context)

    pipeline = Pipeline(
        [
            transport.input(),  # Transport user input
            stt,
            user_aggregator,  # User spoken responses
            llm,  # LLM
            tts,  # TTS
            transport.output(),  # Transport bot output
            assistant_aggregator,  # Assistant spoken responses and tool context
        ]
    )

    worker = PipelineWorker(
        pipeline,
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
        processor_unusable_policy=ProcessorUnusablePolicy.END,
    )

    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)

    await runner.add_workers(worker)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info(f"Client connected: {client}")
        # Kick off the conversation.
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await runner.cancel()

    await runner.run()


async def bot(runner_args: RunnerArguments):
    """Main bot entry point compatible with Pipecat Cloud."""
    # Audio in and out are enabled on every transport by default.
    transport = await create_transport(runner_args)
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
