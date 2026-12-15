#
# Copyright (c) 2025-2026, Daily
#
# SPDX-License-Identifier: BSD 2-Clause License
#

"""Voice agent that calls a phone number through a DIDWW Voice OUT trunk.

The bot sends an INVITE for ``sip:<number>@<DIDWW outbound proxy>``,
answers the trunk's digest challenge with the trunk's credentials, and
runs a Deepgram → OpenAI → Cartesia conversation once the callee picks up.
It places one call and exits when the call ends.

Copy ``env.example`` to ``.env``, fill it in, then::

    uv run bot.py 447700900123

The number is in E.164 without "+". Without an argument the bot dials
``DIAL_NUMBER`` from the environment.
"""

import asyncio
import os
import sys

from dotenv import load_dotenv
from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.sip.connection import SIPConnection
from pipecat.transports.sip.transport import SIPParams, SIPTransport
from pipecat.workers.runner import WorkerRunner

load_dotenv(override=True)

# The Voice OUT trunk's credentials, from the DIDWW panel.
DIDWW_OUT_USER = os.environ["DIDWW_OUT_USER"]
DIDWW_OUT_PASS = os.environ["DIDWW_OUT_PASS"]
# The outbound proxy the trunk page names.
DIDWW_OUT_PROXY = os.getenv("DIDWW_OUT_PROXY", "fra.eu.out.didww.com")
# The caller ID to present: a number on your DIDWW account, E.164 without "+".
CALLER_ID = os.environ["CALLER_ID"]
# This host's public IP address, used in the call's SIP and SDP.
# Unset, the bot runs on loopback only and cannot reach DIDWW.
PUBLIC_IP = os.getenv("PUBLIC_IP") or "127.0.0.1"

SYSTEM_INSTRUCTION = (
    "You are a helpful assistant who has just phoned someone. Your responses will be "
    "spoken aloud, so avoid emojis, bullet points, or other formatting that can't be "
    "spoken. Respond to what the user said in a creative, helpful, and brief way."
)


async def main(number: str):
    """Call one number and run the conversation until either side hangs up.

    Args:
        number: The number to dial, in E.164 without "+".
    """
    connection = SIPConnection(
        # The From user: DIDWW reads the caller ID from it.
        user=CALLER_ID,
        domain=PUBLIC_IP,
        password=DIDWW_OUT_PASS,
        auth_user=DIDWW_OUT_USER,
        transport="udp",
        # The bot only places calls, so nothing registers.
        reg_interval=0,
        net_interface=PUBLIC_IP,
        audio_codecs=("PCMU", "PCMA"),
    )
    transport = SIPTransport(
        connection,
        SIPParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_out_sample_rate=8000,
            # A phoneNumber dial-out becomes sip:<number>@<trunk>.
            trunk=DIDWW_OUT_PROXY,
        ),
    )

    stt = DeepgramSTTService(api_key=os.environ["DEEPGRAM_API_KEY"])

    tts = CartesiaTTSService(
        api_key=os.environ["CARTESIA_API_KEY"],
        settings=CartesiaTTSService.Settings(
            voice="86e30c1d-714b-4074-a1f2-1cb6b552fb49",
        ),
    )

    llm = OpenAILLMService(
        api_key=os.environ["OPENAI_API_KEY"],
        settings=OpenAILLMService.Settings(system_instruction=SYSTEM_INSTRUCTION),
    )

    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )

    pipeline = Pipeline(
        [
            transport.input(),  # Callee audio from DIDWW
            stt,
            user_aggregator,
            llm,
            tts,
            transport.output(),  # Bot audio to DIDWW
            assistant_aggregator,
        ]
    )

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
    )
    runner = WorkerRunner(handle_sigint=True)

    @transport.event_handler("on_connected")
    async def on_connected(transport, *args):
        logger.info(f"Calling {number} via {DIDWW_OUT_PROXY} as {CALLER_ID}")
        _, error = await transport.start_dialout({"phoneNumber": number})
        if error:
            logger.error(f"Call not placed: {error}")
            await runner.cancel()

    @transport.event_handler("on_dialout_error")
    async def on_dialout_error(transport, data):
        logger.error(f"Call failed: {data.get('errorMsg')}")
        await runner.cancel()

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Callee answered")
        context.add_message(
            {"role": "developer", "content": "Say hello and introduce yourself briefly."}
        )
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Call ended")
        await runner.cancel()

    await runner.add_workers(worker)
    await runner.run()


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else os.getenv("DIAL_NUMBER")
    if not target:
        sys.exit("Usage: uv run bot.py <number in E.164 without +>, or set DIAL_NUMBER")
    asyncio.run(main(target.lstrip("+")))
