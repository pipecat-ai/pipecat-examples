#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD 2-Clause License
#
"""A voice agent that remembers callers across calls, using MemorySync.

MemorySyncMemoryService sits between the user context aggregator and the LLM.
On every turn it recalls what this caller said in earlier calls and adds it to
the context, and it sends the caller's new words to MemorySync, which extracts
the facts worth keeping. When a call starts, the bot looks the caller up so it
can greet a returning caller by name.

Required AI services:
- Deepgram (Speech-to-Text)
- OpenAI (LLM)
- Cartesia (Text-to-Speech)
- MemorySync (long-term memory)

Run the bot using::

    uv run bot.py
"""

import asyncio
import os

from dotenv import load_dotenv
from loguru import logger
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.base_transport import BaseTransport
from pipecat.workers.runner import WorkerRunner
from pipecat_memorysync import MemorySyncMemoryService

load_dotenv(override=True)

SYSTEM_INSTRUCTION = (
    "You are a friendly voice assistant with long-term memory. Facts about the caller "
    "from earlier calls may appear in the conversation as background memory. Use them "
    "naturally and never read them out as a list. Your replies are spoken aloud, so keep "
    "them short and conversational, and avoid emojis, bullet points and other formatting."
)

# How long the greeting waits for the caller's memories before going ahead without them.
GREETING_RECALL_TIMEOUT = 2.0


def caller_id(runner_args: RunnerArguments) -> str:
    """A stable id for the person on the other end of the call.

    Memories are stored and recalled under this id, so it must be the same on
    every call from the same person. Phone transports report the caller's
    number. In the browser there is no caller identity, so the id comes from
    MEMORYSYNC_USER_ID: in your own app, use your account id for the user.
    """
    call_data = runner_args.call_data
    if call_data and call_data.from_number:
        return f"phone:{call_data.from_number}"
    return os.getenv("MEMORYSYNC_USER_ID", "demo-caller")


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    """Main bot logic."""
    user_id = caller_id(runner_args)
    logger.info(f"Starting bot for caller {user_id}")

    stt = DeepgramSTTService(api_key=os.getenv("DEEPGRAM_API_KEY"))

    tts = CartesiaTTSService(
        api_key=os.getenv("CARTESIA_API_KEY"),
        settings=CartesiaTTSService.Settings(
            voice="71a7ad14-091c-4e8e-a314-022ece01c121",  # British Reading Lady
        ),
    )

    llm = OpenAILLMService(
        api_key=os.getenv("OPENAI_API_KEY"),
        settings=OpenAILLMService.Settings(system_instruction=SYSTEM_INSTRUCTION),
    )

    memory = MemorySyncMemoryService(
        api_key=os.getenv("MEMORYSYNC_API_KEY"),
        user_id=user_id,
        params=MemorySyncMemoryService.InputParams(
            # A turn waits at most this long for memories, then the reply goes
            # ahead without them. Raise it on a slow connection.
            recall_timeout=float(os.getenv("MEMORYSYNC_RECALL_TIMEOUT", "1.2")),
        ),
    )

    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(context)

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_aggregator,
            memory,  # Recalls memories into the context and sends the caller's new turns
            llm,
            tts,
            transport.output(),
            assistant_aggregator,
        ]
    )

    worker = PipelineWorker(pipeline)

    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")
        # Look the caller up before the first word, so a returning caller is
        # greeted by name. The memory service's own recall waits for a caller
        # turn, and there is none yet.
        try:
            known = await asyncio.wait_for(
                memory.get_context_block(), timeout=GREETING_RECALL_TIMEOUT
            )
        except asyncio.TimeoutError:
            known = ""
        if known:
            greeting = (
                f"{known}\n\nThis caller has called before. Welcome them back, by name if "
                "you know it, and mention one thing you remember about them."
            )
        else:
            greeting = "This is a new caller. Say hello and ask for their name."
        context.add_message({"role": "developer", "content": greeting})
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await runner.cancel()

    await runner.run()

    # Give the last turns of the call time to reach MemorySync, then close the
    # HTTP client.
    await memory.aclose()


async def bot(runner_args: RunnerArguments):
    """Main bot entry point."""
    transport = await create_transport(runner_args)
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
